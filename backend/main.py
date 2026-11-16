import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
from secrets import compare_digest

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError

from .import_contract import ImportBatch, ImportItem, ItemResult
from .storage import ImportConflict, store_import
from . import admin, auth, expert


MAX_BODY_BYTES = 8 * 1024 * 1024
bearer_scheme = HTTPBearer(auto_error=False)


@asynccontextmanager
async def lifespan(app):
    for attribute, variable in (
        ("database_url", "CCRQS_DATABASE_URL"),
        ("import_token", "CCRQS_IMPORT_TOKEN"),
        ("producer_id", "CCRQS_PRODUCER_ID"),
    ):
        value = os.environ.get(variable)
        if not value:
            raise RuntimeError(f"{variable} is required")
        setattr(app.state, attribute, value)
    app.state.public_origin = os.environ.get("CCRQS_PUBLIC_ORIGIN", "http://127.0.0.1:8001").rstrip("/")
    app.state.secure_cookie = app.state.public_origin.startswith("https://")
    auth.bootstrap_admin(app.state.database_url)
    yield


app = FastAPI(title="CCRQS expert data", lifespan=lifespan)
app.include_router(auth.router)
app.include_router(expert.router)
app.include_router(admin.router)
app.include_router(admin.public)


@app.exception_handler(RequestValidationError)
async def invalid_request(request, error):
    fields = [{"loc": entry["loc"], "msg": entry["msg"]} for entry in error.errors()]
    return JSONResponse({"detail": fields}, status_code=422)


@app.middleware("http")
async def portal_headers(request: Request, call_next):
    path = request.url.path
    if path.startswith(("/api/v1/auth/", "/api/v1/admin/", "/api/v1/expert/")):
        if request.method not in ("GET", "HEAD", "OPTIONS") and (
            request.headers.get("origin") != request.app.state.public_origin
        ):
            return JSONResponse({"detail": "Недопустимый источник запроса."}, status_code=403)
    response = await call_next(request)
    if path.startswith("/api/") or path in ("/", "/index.html"):
        response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    if path in ("/", "/index.html"):
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self'; script-src 'self'; object-src 'none'; "
            "base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
        )
    return response


def import_producer(request: Request, credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme)):
    if credentials is None or not compare_digest(
        credentials.credentials.encode("utf-8"), request.app.state.import_token.encode("utf-8")
    ):
        raise HTTPException(401, "invalid import credentials", headers={"WWW-Authenticate": "Bearer"})
    return request.app.state.producer_id


def unique_json_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def validation_detail(error: ValidationError):
    details = []
    for issue in error.errors(include_input=False, include_context=False)[:5]:
        field = ".".join(map(str, issue["loc"])) or "payload"
        details.append(f"{field}: {issue['msg']}")
    return "; ".join(details)


async def read_batch(request: Request):
    media_type = request.headers.get("content-type", "").partition(";")[0].strip().lower()
    if media_type != "application/json":
        raise HTTPException(415, "Content-Type must be application/json")

    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_BODY_BYTES:
            raise HTTPException(413, "import body exceeds 8 MiB")
        body.extend(chunk)
    try:
        data = json.loads(body.decode("utf-8"), object_pairs_hook=unique_json_object)
        return ImportBatch.model_validate(data)
    except ValidationError as error:
        raise HTTPException(422, validation_detail(error)) from None
    except (ValueError, RecursionError):
        raise HTTPException(400, "invalid UTF-8 JSON") from None


def database_ready(database_url):
    try:
        with psycopg.connect(database_url, connect_timeout=3) as connection:
            connection.execute("SELECT 1 FROM model_reviews LIMIT 0")
    except psycopg.Error:
        return False
    return True


@app.get("/health")
def health(request: Request):
    if not database_ready(request.app.state.database_url):
        raise HTTPException(503, "database unavailable")
    return {"status": "ok"}


if os.environ.get("CCRQS_METRICS_ENABLED") == "1":
    from .metrics import register_metrics

    register_metrics(app, database_ready)


@app.post(
    "/api/v1/import", response_model=list[ItemResult], response_model_exclude_none=True,
    openapi_extra={"requestBody": {"required": True, "content": {
        "application/json": {"schema": ImportBatch.model_json_schema()},
    }}},
)
def import_reviews(
    request: Request,
    producer_id: str = Depends(import_producer),
    batch: ImportBatch = Depends(read_batch),
):
    return store_batch(request, producer_id, batch)


@app.post("/api/v1/admin/import", dependencies=[Depends(auth.admin_user)], response_model=list[ItemResult],
          response_model_exclude_none=True)
def admin_import(request: Request, batch: ImportBatch = Depends(read_batch)):
    return store_batch(request, "admin-ui", batch)


def store_batch(request, producer_id, batch):
    results = []
    try:
        with psycopg.connect(request.app.state.database_url, connect_timeout=3) as connection:
            for index, raw_item in enumerate(batch.items):
                try:
                    item = ImportItem.model_validate(raw_item)
                except ValidationError as error:
                    results.append(ItemResult(
                        index=index, status="error", error_code="invalid_item", detail=validation_detail(error),
                    ))
                    continue
                try:
                    results.append(store_import(connection, producer_id, item, index))
                except ImportConflict as error:
                    results.append(ItemResult(
                        index=index, status="error", external_result_id=item.review.external_id,
                        error_code=error.code, detail=str(error),
                    ))
    except psycopg.OperationalError:
        raise HTTPException(503, "database unavailable; retry the batch") from None
    return results


frontend = Path(__file__).resolve().parents[1] / "frontend/dist"
if frontend.is_dir():
    app.mount("/assets", StaticFiles(directory=frontend / "assets"), name="frontend-assets")

    @app.get("/", include_in_schema=False)
    @app.get("/index.html", include_in_schema=False)
    def index():
        return FileResponse(frontend / "index.html")

import json
import os
from contextlib import asynccontextmanager
from secrets import compare_digest

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import ValidationError

from .import_contract import ImportBatch, ImportItem, ItemResult
from .storage import ImportConflict, store_import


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
    yield


app = FastAPI(title="CCRQS expert data", lifespan=lifespan)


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


@app.get("/health")
def health(request: Request):
    try:
        with psycopg.connect(request.app.state.database_url, connect_timeout=3) as connection:
            connection.execute("SELECT 1 FROM model_reviews LIMIT 0")
    except psycopg.Error:
        raise HTTPException(503, "database unavailable") from None
    return {"status": "ok"}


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

from time import perf_counter

from fastapi import Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest

from .study_metrics import study_metrics


PROBE_PATHS = {"/health", "/metrics"}
HTTP_METHODS = {"GET", "HEAD", "OPTIONS", "POST", "PUT", "PATCH", "DELETE"}


class RequestMetrics:
    def __init__(self, app, requests, duration):
        self.app = app
        self.requests = requests
        self.duration = duration

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"] in PROBE_PATHS:
            await self.app(scope, receive, send)
            return

        started = perf_counter()
        status = 500

        async def record_status(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, record_status)
        finally:
            # Route templates keep IDs and arbitrary missing paths out of metric labels.
            route = getattr(scope.get("route"), "path", "unmatched")
            method = scope["method"] if scope["method"] in HTTP_METHODS else "OTHER"
            self.requests.labels(method, route, status).inc()
            self.duration.labels(route).observe(perf_counter() - started)


def register_metrics(app, database_ready):
    requests = Counter(
        "ccrqs_http_requests_total", "HTTP requests handled by the portal.", ("method", "route", "status")
    )
    duration = Histogram(
        "ccrqs_http_request_duration_seconds", "Time spent serving portal requests.", ("route",)
    )
    database_up = Gauge("ccrqs_database_up", "Whether the portal can query PostgreSQL.")
    app.add_middleware(RequestMetrics, requests=requests, duration=duration)

    @app.get("/metrics", include_in_schema=False)
    def metrics(request: Request):
        database_url = request.app.state.database_url
        database_up.set(int(database_ready(database_url)))
        return Response(generate_latest() + study_metrics(database_url),
                        headers={"Content-Type": CONTENT_TYPE_LATEST})

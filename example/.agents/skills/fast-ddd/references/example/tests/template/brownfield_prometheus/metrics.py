import gzip
import os
from collections.abc import Awaitable, Callable
from secrets import compare_digest
from time import monotonic

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
    multiprocess,
)
from sqlalchemy.pool import QueuePool
from starlette._utils import get_route_path
from starlette.types import ASGIApp, Receive, Scope, Send


class Metrics:
    def __init__(self, pool: QueuePool | None = None) -> None:
        self._multiprocess = bool(os.environ.get("PROMETHEUS_MULTIPROC_DIR"))
        if pool is not None and self._multiprocess:
            raise ValueError("scrape each pool in single-process mode")
        self._registry = registry = CollectorRegistry()
        self.active = Gauge(
            "http_in_progress", "In-flight requests", multiprocess_mode="livesum", registry=registry
        )
        self.attempts = Counter("worker_attempts", "Deliveries", registry=registry)
        self.results = Counter("worker_results", "Outcomes", ["result"], registry=registry)
        for result in ("DONE", "FAILED"):
            self.results.labels(result)
        self.duration = Histogram(
            "worker_duration_seconds",
            "Processing time",
            buckets=(0.1, 0.25, 0.5),
            registry=registry,
        )
        if pool is not None:
            connections = Gauge("db_connections", "Pool usage", ["state"], registry=registry)
            connections.labels("used").set_function(pool.checkedout)
            connections.labels("idle").set_function(pool.checkedin)

    def scrape(self) -> bytes:
        if self._multiprocess:
            registry = CollectorRegistry(support_collectors_without_names=True)
            multiprocess.MultiProcessCollector(registry)
            return generate_latest(registry)
        return generate_latest(self._registry)


class Worker:
    def __init__(self, metrics: Metrics, clock: Callable[[], float] = monotonic) -> None:
        self._metrics = metrics
        self._clock = clock
        self._done: set[int] = set()
        self._closed = False

    def process(self, key: int, handle: Callable[[], None]) -> None:
        if self._closed:
            raise RuntimeError("worker closed")
        self._metrics.attempts.inc()
        if key in self._done:
            return
        start = self._clock()
        try:
            handle()
        except Exception:
            self._metrics.results.labels("FAILED").inc()
            raise
        else:
            self._done.add(key)
            self._metrics.results.labels("DONE").inc()
        finally:
            self._metrics.duration.observe(self._clock() - start)

    def close(self) -> None:
        self._closed = True


class _InProgress:
    def __init__(self, app: ASGIApp, metrics: Metrics) -> None:
        self._app = app
        self._active = metrics.active

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or get_route_path(scope) == "/metrics":
            await self._app(scope, receive, send)
            return
        self._active.inc()
        try:
            await self._app(scope, receive, send)
        finally:
            self._active.dec()


def create_app(metrics: Metrics, token: str, work: Callable[[], Awaitable[None]] | None) -> FastAPI:
    if not token:
        raise ValueError("missing token")

    async def authorize(request: Request) -> None:
        if not compare_digest(
            request.headers.get("authorization", "").encode(), f"Bearer {token}".encode()
        ):
            raise HTTPException(401, "Unauthorized", headers={"WWW-Authenticate": "Bearer"})

    app = FastAPI(dependencies=[Depends(authorize)], openapi_url=None)
    app.add_middleware(_InProgress, metrics=metrics)

    @app.get("/metrics")
    def scrape(request: Request) -> Response:
        data = metrics.scrape()
        headers = {"Content-Type": CONTENT_TYPE_LATEST, "Vary": "Accept-Encoding"}
        encodings = request.headers.get("accept-encoding", "").lower().split(",")
        if any(item.strip() == "gzip" for item in encodings):
            data = gzip.compress(data)
            headers["Content-Encoding"] = "gzip"
        return Response(data, headers=headers)

    if work is not None:

        @app.post("/work", status_code=204)
        async def run() -> Response:
            await work()
            return Response(status_code=204)

    return app

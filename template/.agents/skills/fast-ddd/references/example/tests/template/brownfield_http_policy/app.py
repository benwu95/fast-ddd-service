import logging
from collections.abc import AsyncGenerator, Awaitable, Callable, Coroutine
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from functools import partial
from urllib.parse import quote

import httpx2
from fast_ddd.context import current_trace_id, trace_scope, unit_of_work_context
from fast_ddd.errors import LockConflict
from fast_ddd_adapter.controller import execute
from fast_ddd_adapter.observability import Telemetry, resolve_trace_id
from fast_ddd_adapter.session import SessionProvider, session_provider_scope
from fast_ddd_port.auth import JwtVerifier, principal_scope
from fast_ddd_port.problems import HttpProblem
from fast_ddd_port.settings import JwtSettings
from fastapi import APIRouter, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from pydantic import BaseModel, Field
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from starlette.datastructures import MutableHeaders
from starlette.middleware.cors import CORSMiddleware
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger("brownfield_http_policy")


@dataclass(frozen=True)
class KernelRuntime:
    engine: AsyncEngine
    sessions: async_sessionmaker[AsyncSession]
    telemetry: Telemetry


class RecordData(BaseModel):
    name: str


class RecordInput(BaseModel):
    data: RecordData


class RecordReceipt(BaseModel):
    record_id: str = Field(serialization_alias="recordId")
    name: str


class Rejection(BaseModel):
    code: str
    reason: str | None = None


async def save_record(record_id: str, body: RecordInput) -> RecordReceipt:
    return RecordReceipt(record_id=record_id, name=body.data.name)


async def render_auth_error(_: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, HttpProblem)
    return JSONResponse({"code": error.code}, status_code=error.status, headers=error.headers)


async def render_invalid_body(_: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, RequestValidationError)
    return JSONResponse(
        {"code": "request.invalid", "reason": error.errors()[0]["type"]},
        status_code=422,
    )


async def render_write_failure(_: Request, error: Exception) -> JSONResponse:
    logger.warning("record write failed", extra={"failure_type": type(error).__name__})
    return JSONResponse({"code": "server.internal_error"}, status_code=500)


class RequestAudit:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        trace_id = resolve_trace_id()
        status: int | None = None
        route_template: str | None = None

        async def capture_response(message: Message) -> None:
            nonlocal status, route_template
            if message["type"] == "http.response.start":
                status = message["status"]
                route = scope.get("route")
                if isinstance(route, APIRoute):
                    route_template = route.path_format
                MutableHeaders(scope=message)["X-Trace-Id"] = trace_id
            await send(message)

        with trace_scope(trace_id):
            try:
                await self.app(scope, receive, capture_response)
            finally:
                if status is not None:
                    logger.info(
                        "request completed",
                        extra={
                            "method": scope["method"],
                            "route": route_template,
                            "status": status,
                        },
                    )


def create_app(
    settings: JwtSettings,
    jwks_transport: httpx2.AsyncBaseTransport,
    *,
    kernel: KernelRuntime | None = None,
    save: Callable[[str, RecordInput], Awaitable[RecordReceipt]] = save_record,
) -> FastAPI:
    verifier: JwtVerifier | None = None

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncGenerator[None]:
        nonlocal verifier
        async with AsyncExitStack() as resources:
            if kernel is not None:
                resources.callback(kernel.telemetry.shutdown)
                resources.push_async_callback(kernel.engine.dispose)
            client = await resources.enter_async_context(
                httpx2.AsyncClient(transport=jwks_transport)
            )
            verifier = JwtVerifier(settings, client)
            try:
                yield
            finally:
                verifier = None

    class LegacyRoute(APIRoute):
        def get_route_handler(self) -> Callable[[Request], Coroutine[object, object, Response]]:
            handler = super().get_route_handler()

            async def authenticated(request: Request) -> Response:
                scheme, _, token = request.headers.get("authorization", "").partition(" ")
                if scheme.lower() != "bearer" or not token.strip():
                    raise HttpProblem(
                        "auth.unauthenticated", headers={"WWW-Authenticate": "Bearer"}
                    )
                if verifier is None:
                    raise RuntimeError("start ASGI lifespan before serving requests")
                principal = await verifier.verify(token.strip())
                if kernel is None:
                    return await handler(request)

                with (
                    principal_scope(principal),
                    unit_of_work_context(
                        user=principal.user,
                        organization_id=principal.organization_id,
                        trace_id=current_trace_id(),
                    ),
                    session_provider_scope(SessionProvider(kernel.sessions)),
                ):
                    return await handler(request)

            return authenticated

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None)
    app.add_exception_handler(HttpProblem, render_auth_error)
    app.add_exception_handler(RequestValidationError, render_invalid_body)
    app.add_exception_handler(LockConflict, render_write_failure)
    app.add_exception_handler(DBAPIError, render_write_failure)

    router = APIRouter(route_class=LegacyRoute)

    @router.put("/records/{record_id}", operation_id="putRecordAttachment", response_class=Response)
    async def put_record_attachment(record_id: str, request: Request) -> Response:
        response = Response(
            await request.body(),
            media_type="application/octet-stream",
            headers={"X-Record-Id": quote(record_id, safe="")},
        )
        response.headers.append("Vary", "Accept-Encoding")
        response.headers.append("Vary", "X-Legacy")
        return response

    @router.post(
        "/records/{record_id}",
        operation_id="saveRecord",
        responses={401: {"model": Rejection}, 422: {"model": Rejection}, 500: {"model": Rejection}},
    )
    async def post_record(record_id: str, body: RecordInput) -> RecordReceipt:
        operation = partial(save, record_id, body)
        return await execute(operation) if kernel is not None else await operation()

    app.include_router(router)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["https://legacy.example.test"],
        allow_methods=["PUT", "POST"],
        allow_credentials=True,
        allow_headers=["Authorization", "Content-Type"],
        expose_headers=["X-Trace-Id", "X-Record-Id"],
    )
    app.add_middleware(RequestAudit)
    if kernel is not None:
        FastAPIInstrumentor.instrument_app(
            app,
            tracer_provider=kernel.telemetry.tracer_provider,
            meter_provider=kernel.telemetry.meter_provider,
            http_capture_headers_server_request=["^$"],
            http_capture_headers_server_response=["^$"],
        )
    return app

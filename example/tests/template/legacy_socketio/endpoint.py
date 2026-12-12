import asyncio
import logging
from collections.abc import AsyncGenerator, Awaitable, Callable, Coroutine, Mapping
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from importlib.metadata import version
from inspect import isasyncgen, iscoroutine
from typing import Annotated, cast, override

from fast_ddd.serialization import to_camel
from fast_ddd_port.problems import install_problem_handlers
from fastapi import Depends, FastAPI, HTTPException, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict

from .command import RoomDenied
from .contract import (
    DENIED,
    JOINED,
    NAMESPACE,
    SOCKET_PATH,
    Identity,
    Notification,
    RoomOwner,
    Sender,
    VerifyIdentity,
    can_access_room,
)
from .sdk import ASGIApp, AsyncRedisManager, AsyncServer, EngineIOServer
from .sender import LegacySender, close_step, managed_redis

_LOG = logging.getLogger(__name__)


class _EngineIO(EngineIOServer):
    def __init__(self, **options: object) -> None:
        super().__init__(**options)
        self._tasks: set[asyncio.Task[object]] = set()

    @override
    def start_background_task(
        self,
        target: Callable[..., Coroutine[object, object, object]],
        *args: object,
        **kwargs: object,
    ) -> asyncio.Task[object]:
        task = super().start_background_task(target, *args, **kwargs)
        self._tasks.add(task)
        task.add_done_callback(self._finished)
        return task

    def _finished(self, task: asyncio.Task[object]) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and (error := task.exception()) is not None:
            _LOG.error("Engine.IO background task failed", exc_info=error)

    async def stop_remaining_tasks(self) -> None:
        tasks = tuple(self._tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


class _SocketServer(AsyncServer):
    @override
    def _engineio_server_class(self) -> type[_EngineIO]:
        return _EngineIO

    def transport_open(self, eio_sid: str | None) -> bool:
        transport = self.eio.sockets.get(eio_sid) if eio_sid is not None else None
        return transport is not None and not transport.closing and not transport.closed

    @override
    async def _handle_connect(self, eio_sid: str, namespace: str | None, data: object) -> None:
        try:
            await super()._handle_connect(eio_sid, namespace, data)
        finally:
            namespace = namespace or "/"
            sid = self.manager.sid_from_eio_sid(eio_sid, namespace)
            if sid is not None and (
                self.manager.is_pre_connected(sid, namespace) or not self.transport_open(eio_sid)
            ):
                await self.manager.disconnect(sid, namespace, ignore_queue=True)


class _SocketHandlers:
    def __init__(self, server: _SocketServer, verify: VerifyIdentity, owners: RoomOwner) -> None:
        self._server = server
        self._verify = verify
        self._owners = owners

    def _transport_open(self, sid: str) -> bool:
        return self._server.transport_open(self._server.manager.eio_sid_from_sid(sid, NAMESPACE))

    async def connect(self, sid: str, _environ: object, auth: object = None) -> bool:
        if not isinstance(auth, Mapping):
            return False
        token = cast(Mapping[object, object], auth).get("token")
        if not isinstance(token, str) or not token:
            return False
        try:
            identity = await self._verify(token)
        except asyncio.CancelledError:
            # Socket.IO 5.18.1 treats a cancelled connect handler as a successful result.
            return False
        except Exception as error:
            _LOG.warning("Socket.IO identity verification failed (%s)", type(error).__name__)
            return False
        if identity is None or not self._transport_open(sid):
            return False
        await self._server.save_session(sid, {"identity": identity}, namespace=NAMESPACE)
        return True

    async def join(self, sid: str, room: object) -> dict[str, bool]:
        if not self._transport_open(sid):
            return DENIED
        session = await self._server.get_session(sid, namespace=NAMESPACE)
        identity = session.get("identity")
        if (
            not isinstance(identity, Identity)
            or not identity.can_read
            or not isinstance(room, str)
            or not can_access_room(identity, room, self._owners)
        ):
            return DENIED
        await self._server.enter_room(sid, room, namespace=NAMESPACE)
        return JOINED

    async def disconnect(self, sid: str, _reason: str) -> None:
        if self._transport_open(sid):
            await self._server.save_session(sid, {}, namespace=NAMESPACE)


type Update = Callable[[Identity, Notification, Sender], Awaitable[None]]


class _UpdateRequest(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, strict=True, extra="forbid")

    update_id: str
    note: str


def _http_app(verify: VerifyIdentity, update: Update | None, sender: Sender) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    install_problem_handlers(app)
    if update is None:
        return app

    bearer = HTTPBearer(auto_error=False)

    async def authenticate(
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    ) -> Identity:
        identity = None if credentials is None else await verify(credentials.credentials)
        if identity is None:
            raise HTTPException(status_code=401, headers={"WWW-Authenticate": "Bearer"})
        return identity

    @app.post("/records/{room}", status_code=204, response_class=Response)
    async def record(
        room: str, request: _UpdateRequest, identity: Annotated[Identity, Depends(authenticate)]
    ) -> Response:
        try:
            await update(identity, Notification(room, request.update_id, request.note), sender)
        except RoomDenied as error:
            raise HTTPException(status_code=403) from error
        return Response(status_code=204)

    return app


@dataclass(frozen=True)
class Endpoint:
    app: ASGIApp
    server: AsyncServer
    manager: AsyncRedisManager
    send: Sender


async def _close_transports(server: AsyncServer) -> None:
    sockets = server.eio.sockets
    try:
        async with asyncio.TaskGroup() as tasks:
            for transport in tuple(sockets.values()):
                # A polling peer with no pending GET cannot drain its close packet.
                tasks.create_task(transport.close(wait=False))
    finally:
        sockets.clear()


async def _check_manager(manager: AsyncRedisManager) -> None:
    check = getattr(manager, "is_pre_connected", None)
    if callable(check):
        try:
            # An unused SID must synchronously report no pending connection.
            result: object = check("preflight", NAMESPACE)
        except Exception:
            pass
        else:
            if result is False:
                return
            if iscoroutine(result):
                result.close()
            elif isasyncgen(result):
                await result.aclose()
            elif isinstance(result, asyncio.Future):
                result.cancel()
                await asyncio.gather(cast(asyncio.Future[object], result), return_exceptions=True)
    installed = ", ".join(
        f"{name}=={version(name)}" for name in ("python-socketio", "python-engineio", "redis")
    )
    raise RuntimeError(
        "Socket.IO requires synchronous manager.is_pre_connected(sid, namespace). "
        f"Installed: {installed}. "
        "Last verified: python-socketio==5.18.1, python-engineio==4.15.1, redis==7.4.0"
    )


@asynccontextmanager
async def socket_endpoint(
    url: str,
    channel: str,
    *,
    verify: VerifyIdentity,
    owners: RoomOwner,
    update: Update | None = None,
    ping_interval: int = 25,
    ping_timeout: int = 20,
) -> AsyncGenerator[Endpoint]:
    async with AsyncExitStack() as background, AsyncExitStack() as stack:
        manager = await stack.enter_async_context(managed_redis(url, channel))
        await _check_manager(manager)
        server = _SocketServer(
            client_manager=manager,
            async_mode="asgi",
            transports=["polling", "websocket"],
            async_handlers=False,
            ping_interval=ping_interval,
            ping_timeout=ping_timeout,
        )
        engine = server.eio
        assert isinstance(engine, _EngineIO)
        background.push_async_callback(close_step, "Engine.IO tasks", engine.stop_remaining_tasks)
        stack.push_async_callback(close_step, "Socket.IO server", server.shutdown)
        stack.push_async_callback(
            close_step, "Engine.IO transports", lambda: _close_transports(server)
        )
        handlers = _SocketHandlers(server, verify, owners)
        server.on("connect", handlers.connect, namespace=NAMESPACE)
        server.on("join", handlers.join, namespace=NAMESPACE)
        server.on("disconnect", handlers.disconnect, namespace=NAMESPACE)
        sender = LegacySender(server)
        app = ASGIApp(server, _http_app(verify, update, sender), socketio_path=SOCKET_PATH)
        yield Endpoint(app, server, manager, sender)

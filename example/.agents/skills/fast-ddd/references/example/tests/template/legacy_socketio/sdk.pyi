from asyncio import Task
from collections.abc import Awaitable, Callable, Coroutine, Mapping, Sequence
from logging import Logger

from aiohttp import ClientSession
from fast_ddd.serialization import JsonValue
from redis.asyncio import Redis
from redis.asyncio.client import PubSub
from starlette.types import ASGIApp as ASGIApplication
from starlette.types import Receive, Scope, Send

class ConnectionError(Exception): ...

class AsyncRedisManager:
    thread: Task[None] | None
    redis: Redis | None
    pubsub: PubSub | None
    connected: bool
    pending_connect: Mapping[str, Sequence[str]]
    rooms: Mapping[str, object]
    def __init__(
        self, url: str, *, channel: str, write_only: bool = False, logger: Logger | None = None
    ) -> None: ...
    def _redis_connect(self) -> None: ...
    async def emit(self, event: str, data: JsonValue, *, namespace: str, room: str) -> None: ...
    def eio_sid_from_sid(self, sid: str, namespace: str) -> str | None: ...
    def sid_from_eio_sid(self, eio_sid: str, namespace: str) -> str | None: ...
    def is_pre_connected(self, sid: str, namespace: str) -> bool: ...
    async def disconnect(self, sid: str, namespace: str, *, ignore_queue: bool) -> None: ...

class _EngineIOSocket:
    closed: bool
    closing: bool
    async def close(self, *, wait: bool) -> None: ...

class EngineIOServer:
    sockets: dict[str, _EngineIOSocket]
    service_task_handle: Task[None] | None
    def __init__(self, **options: object) -> None: ...
    def start_background_task(
        self,
        target: Callable[..., Coroutine[object, object, object]],
        *args: object,
        **kwargs: object,
    ) -> Task[object]: ...

class AsyncServer:
    eio: EngineIOServer
    manager: AsyncRedisManager
    def __init__(
        self,
        client_manager: AsyncRedisManager,
        *,
        async_mode: str,
        transports: Sequence[str],
        async_handlers: bool,
        ping_interval: int,
        ping_timeout: int,
    ) -> None: ...
    def on(
        self, event: str, handler: Callable[..., Awaitable[object]], *, namespace: str
    ) -> None: ...
    async def emit(self, event: str, data: JsonValue, *, namespace: str, room: str) -> None: ...
    async def enter_room(self, sid: str, room: str, *, namespace: str) -> None: ...
    def rooms(self, sid: str, *, namespace: str) -> list[str]: ...
    async def get_session(self, sid: str, *, namespace: str) -> Mapping[str, object]: ...
    async def save_session(
        self, sid: str, session: dict[str, object], *, namespace: str
    ) -> None: ...
    async def shutdown(self) -> None: ...
    def _engineio_server_class(self) -> type[EngineIOServer]: ...
    async def _handle_connect(self, eio_sid: str, namespace: str | None, data: object) -> None: ...

class AsyncClient:
    connected: bool
    def __init__(
        self, *, reconnection: bool, http_session: ClientSession, handle_sigint: bool
    ) -> None: ...
    def on(
        self, event: str, handler: Callable[..., Awaitable[object]], *, namespace: str
    ) -> None: ...
    async def connect(
        self,
        url: str,
        *,
        auth: Mapping[str, str] | None = None,
        transports: Sequence[str],
        namespaces: Sequence[str],
        socketio_path: str,
        wait_timeout: float,
    ) -> None: ...
    async def call(
        self,
        event: str,
        data: JsonValue,
        *,
        namespace: str,
        timeout: float,  # noqa: ASYNC109
    ) -> object: ...
    async def disconnect(self) -> None: ...
    async def shutdown(self) -> None: ...
    def get_sid(self, namespace: str) -> str | None: ...
    def transport(self) -> str: ...

class ASGIApp:
    def __init__(
        self, socketio_server: AsyncServer, other_asgi_app: ASGIApplication, *, socketio_path: str
    ) -> None: ...
    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None: ...

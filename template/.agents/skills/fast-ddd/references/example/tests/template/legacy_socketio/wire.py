import asyncio
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

from aiohttp import ClientSession, ClientTimeout
from uvicorn import Config, Server

from .contract import EVENT, NAMESPACE, SOCKET_PATH, Identity, VerifyIdentity
from .endpoint import Endpoint, Update, socket_endpoint
from .sdk import AsyncClient
from .sender import close_step

ROOM = "41"
FOREIGN_ROOM = "42"
OTHER_ROOM = "43"
OWNERS = {ROOM: "north", FOREIGN_ROOM: "south", OTHER_ROOM: "north"}
_IDENTITIES = {
    "member": Identity("north", can_read=True, can_write=True),
    "denied": Identity("north", can_read=False, can_write=False),
    "foreign": Identity("south", can_read=True, can_write=True),
}


async def verify_identity(token: str) -> Identity | None:
    return _IDENTITIES.get(token)


async def wait_until(ready: Callable[[], bool]) -> None:
    async with asyncio.timeout(4):
        while not ready():  # noqa: ASYNC110 - SDK state has no readiness event.
            await asyncio.sleep(0.02)


@dataclass(frozen=True)
class Worker:
    url: str
    endpoint: Endpoint


@asynccontextmanager
async def worker(
    redis_url: str,
    channel: str,
    *,
    update: Update | None = None,
    verify: VerifyIdentity = verify_identity,
    ping_interval: int = 1,
) -> AsyncGenerator[Worker]:
    async with socket_endpoint(
        redis_url,
        channel,
        verify=verify,
        owners=OWNERS.get,
        update=update,
        ping_interval=ping_interval,
        ping_timeout=2,
    ) as endpoint:
        server = Server(
            Config(
                endpoint.app,
                host="127.0.0.1",
                port=0,
                ws="wsproto",
                log_config=None,
                access_log=False,
                timeout_graceful_shutdown=4,
            ),
        )
        task = asyncio.create_task(server.serve())
        try:
            await wait_until(lambda: server.started or task.done())
            assert server.started
            port: int = server.servers[0].sockets[0].getsockname()[1]
            yield Worker(f"http://127.0.0.1:{port}", endpoint)
        finally:
            server.should_exit = True
            async with asyncio.timeout(6):
                await task


@dataclass
class WireClient:
    client: AsyncClient
    http: ClientSession
    received: asyncio.Queue[object] = field(default_factory=asyncio.Queue[object])

    async def connect(self, url: str, transport: str, token: str | None = "member") -> None:
        await self.client.connect(
            url,
            auth=None if token is None else {"token": token},
            transports=[transport],
            namespaces=[NAMESPACE],
            socketio_path=SOCKET_PATH,
            wait_timeout=2,
        )
        assert self.client.transport() == transport

    async def join(self, room: str) -> object:
        return await self.client.call("join", room, namespace=NAMESPACE, timeout=2)

    async def receipt(self) -> object:
        async with asyncio.timeout(4):
            return await self.received.get()

    async def no_receipt(self) -> None:
        try:
            async with asyncio.timeout(0.15):
                extra = await self.received.get()
        except TimeoutError:
            return
        raise AssertionError(f"unexpected Socket.IO event: {extra!r}")


@asynccontextmanager
async def wire_client() -> AsyncGenerator[WireClient]:
    async with ClientSession(timeout=ClientTimeout(total=5)) as http:
        client = WireClient(
            AsyncClient(reconnection=False, http_session=http, handle_sigint=False), http
        )

        async def receive(payload: object) -> None:
            client.received.put_nowait(payload)

        client.client.on(EVENT, receive, namespace=NAMESPACE)
        try:
            yield client
        finally:
            await close_step("Socket.IO client", client.client.shutdown)


@asynccontextmanager
async def connected(url: str, transport: str, token: str = "member") -> AsyncGenerator[WireClient]:
    async with wire_client() as client:
        await client.connect(url, transport, token)
        yield client

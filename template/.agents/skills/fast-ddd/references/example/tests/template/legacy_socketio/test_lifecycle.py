import asyncio
from importlib.metadata import version
from inspect import signature

import pytest
from aiohttp import ClientSession

from .conftest import RedisCase
from .contract import Identity, Notification
from .sdk import ASGIApp, AsyncClient, AsyncRedisManager, AsyncServer, ConnectionError
from .wire import ROOM, connected, wait_until, wire_client, worker


def _heartbeat_tasks() -> set[asyncio.Task[object]]:
    return {
        task
        for task in asyncio.all_tasks()
        if getattr(task.get_coro(), "__qualname__", "").endswith("._send_ping")
    }


def test_sdk_versions_and_parameters_used_by_the_adapter() -> None:
    assert version("python-socketio") == "5.18.1"
    assert version("python-engineio") == "4.15.1"
    assert version("redis") == "7.4.0"
    contracts = (
        (AsyncRedisManager.__init__, {"url", "channel", "write_only", "logger"}),
        (AsyncRedisManager._redis_connect, {"self"}),
        (AsyncRedisManager.emit, {"event", "data", "namespace", "room"}),
        (AsyncServer.emit, {"event", "data", "namespace", "room"}),
        (AsyncServer.enter_room, {"sid", "room", "namespace"}),
        (ASGIApp.__init__, {"socketio_server", "other_asgi_app", "socketio_path"}),
        (AsyncClient.connect, {"url", "auth", "transports", "namespaces", "socketio_path"}),
        (AsyncClient.call, {"event", "data", "namespace", "timeout"}),
    )
    for method, parameters in contracts:
        assert parameters <= signature(method).parameters.keys()


@pytest.mark.parametrize("transport", ["polling", "websocket"])
async def test_server_manager_and_client_release_resources(
    redis_case: RedisCase, transport: str
) -> None:
    before = _heartbeat_tasks()
    async with worker(
        redis_case.producer_url,
        redis_case.channel,
        ping_interval=25 if transport == "websocket" else 1,
    ) as live:
        async with connected(live.url, transport) as client:
            assert await client.join(ROOM) == {"joined": True}
            await redis_case.wait_for_subscribers(1)
            listener = live.endpoint.manager.thread
            assert listener is not None
            assert not listener.done()
            service_task = live.endpoint.server.eio.service_task_handle
            assert service_task is not None
            assert not service_task.done()
            update = Notification(ROOM, "before-close", "Ready")
            await live.endpoint.send(update)
            assert await client.receipt() == update.payload()
            assert await redis_case.producer_connections() == 2

        assert client.http.closed
        assert not client.client.connected
        if transport == "websocket":
            assert _heartbeat_tasks() - before

    assert listener.done()
    assert service_task.done()
    assert live.endpoint.server.eio.sockets == {}
    assert _heartbeat_tasks() <= before
    await redis_case.wait_for_subscribers(0)
    assert await redis_case.producer_connections() == 0


async def test_shutdown_closes_polling_transport_without_a_pending_poll(
    redis_case: RedisCase,
) -> None:
    before = _heartbeat_tasks()
    async with (
        worker(redis_case.producer_url, redis_case.channel, ping_interval=25) as live,
        ClientSession() as http,
    ):
        async with http.get(
            f"{live.url}/live/socket.io/",
            params={"EIO": "4", "transport": "polling"},
        ) as response:
            assert response.status == 200
            assert (await response.text()).startswith("0{")
        assert len(live.endpoint.server.eio.sockets) == 1
        await redis_case.wait_for_subscribers(1)
        assert _heartbeat_tasks() - before

    assert live.endpoint.server.eio.sockets == {}
    assert _heartbeat_tasks() <= before
    await redis_case.wait_for_subscribers(0)
    assert await redis_case.producer_connections() == 0


@pytest.mark.parametrize("failure", ["timeout", "cancelled", "disconnected"])
async def test_failed_identity_lookup_discards_pending_namespace_state(
    redis_case: RedisCase,
    failure: str,
) -> None:
    started = asyncio.Event()
    resume = asyncio.Event()

    async def verify(_token: str) -> Identity:
        if failure == "timeout":
            raise TimeoutError("identity backend timed out")
        if failure == "cancelled":
            raise asyncio.CancelledError
        started.set()
        await resume.wait()
        return Identity("north", can_read=True, can_write=True)

    async with (
        worker(redis_case.url, redis_case.channel, verify=verify) as live,
        wire_client() as client,
    ):

        async def attempt_connection() -> None:
            with pytest.raises(ConnectionError):
                await client.connect(live.url, "websocket")

        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(attempt_connection())
            if failure == "disconnected":
                try:
                    async with asyncio.timeout(4):
                        await started.wait()
                    (transport,) = live.endpoint.server.eio.sockets.values()
                    await transport.close(wait=False)
                finally:
                    resume.set()

        manager = live.endpoint.manager
        await wait_until(lambda: not manager.pending_connect)
        assert manager.rooms == {}
        assert not client.client.connected

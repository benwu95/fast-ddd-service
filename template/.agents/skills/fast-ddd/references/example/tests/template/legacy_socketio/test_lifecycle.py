import asyncio
from collections.abc import AsyncIterator, Coroutine
from functools import wraps
from importlib.metadata import version
from inspect import signature

import pytest
from aiohttp import ClientSession

from .conftest import RedisCase
from .contract import Identity, Notification
from .endpoint import socket_endpoint
from .sdk import ASGIApp, AsyncClient, AsyncRedisManager, AsyncServer, ConnectionError
from .wire import OWNERS, ROOM, connected, verify_identity, wait_until, wire_client, worker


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
    await redis_case.check_closed()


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
    await redis_case.check_closed()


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


def _wrong_signature(_self: object, _sid: str) -> bool:
    return False


async def _async_check(_self: object, _sid: str, _namespace: str) -> bool:
    return False


class _AsyncCallable:
    async def __call__(self, _sid: str, _namespace: str) -> bool:
        return False


@wraps(_async_check)
def _wrapped(self: object, sid: str, namespace: str) -> Coroutine[object, object, bool]:
    return _async_check(self, sid, namespace)


async def _stream(_self: object, _sid: str, _namespace: str) -> AsyncIterator[bool]:
    yield False


@pytest.mark.parametrize(
    "method", [None, _wrong_signature, _async_check, _AsyncCallable(), _wrapped, _stream]
)
async def test_preflight_rejects_an_incompatible_manager(
    redis_case: RedisCase, method: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(AsyncRedisManager, "is_pre_connected", method)
    before = asyncio.all_tasks()
    with pytest.raises(RuntimeError, match="is_pre_connected") as caught:
        async with socket_endpoint(
            redis_case.producer_url, redis_case.channel, verify=verify_identity, owners=OWNERS.get
        ):
            pytest.fail("incompatible endpoint accepted")
    diagnostic = str(caught.value)
    for package in ("python-socketio", "python-engineio", "redis"):
        assert f"{package}=={version(package)}" in diagnostic
    assert "verified" in diagnostic
    assert not asyncio.all_tasks() - before
    await redis_case.check_closed()


async def test_shutdown_failure_is_observable(
    redis_case: RedisCase, caplog: pytest.LogCaptureFixture
) -> None:
    started = asyncio.Event()

    async def fail_on_cancel() -> None:
        started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError as exc:
            raise RuntimeError("shutdown probe") from exc

    async with socket_endpoint(
        redis_case.producer_url, redis_case.channel, verify=verify_identity, owners=OWNERS.get
    ) as endpoint:
        task = endpoint.server.eio.start_background_task(fail_on_cancel)
        async with asyncio.timeout(4):
            await started.wait()
    assert task.done()
    assert "shutdown probe" in caplog.text
    assert await redis_case.producer_connections() == 0

import asyncio
import logging
from collections.abc import AsyncGenerator
from contextlib import nullcontext
from typing import cast
from unittest.mock import AsyncMock, Mock, call

import httpx2
import pytest

from app.bootstrap import Runtime
from tests.runtime.support import runtime


async def test_api_start_failure_closes_broker_and_runtime() -> None:
    from fast_ddd_port.auth import JwtVerifier

    from app.main import build_app

    resources = runtime()
    resources.broker.connect.side_effect = OSError("API broker down")
    app = build_app(cast(Runtime, resources), cast(JwtVerifier, Mock()))
    with pytest.raises(OSError, match="API broker down"):
        async with app.router.lifespan_context(app):
            pytest.fail("startup should fail")
    resources.broker.stop.assert_awaited_once()
    resources.close.assert_awaited_once()


async def test_consumer_start_failure_closes_broker_and_runtime(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fast_ddd_adapter.messaging import create_broker

    from app.consumer import build_consumer

    resources = runtime()
    resources.broker = create_broker("amqp://guest:guest@localhost/")
    start, stop = AsyncMock(side_effect=OSError("consumer broker down")), AsyncMock()
    monkeypatch.setattr(resources.broker, "start", start)
    monkeypatch.setattr(resources.broker, "stop", stop)
    app = build_consumer(cast(Runtime, resources))
    with pytest.raises(OSError, match="consumer broker down"):
        async with app.start_lifespan_context():
            await asyncio.sleep(0.01)
    stop.assert_awaited_once()
    resources.close.assert_awaited_once()


async def test_api_shutdown_error_still_closes_runtime() -> None:
    from fast_ddd_port.auth import JwtVerifier

    from app.main import build_app

    resources = runtime()
    resources.broker.stop.side_effect = OSError("broker close failed")
    app = build_app(cast(Runtime, resources), cast(JwtVerifier, Mock()))
    with pytest.raises(OSError, match="broker close failed"):
        async with app.router.lifespan_context(app):
            pass
    resources.close.assert_awaited_once()


@pytest.mark.parametrize("close_fails", [False, True])
async def test_consumer_broker_shutdown_always_closes_runtime_once(
    monkeypatch: pytest.MonkeyPatch, close_fails: bool
) -> None:
    from fast_ddd_adapter.messaging import create_broker

    from app.consumer import build_consumer

    resources = runtime()
    resources.broker = create_broker("amqp://guest:guest@localhost/")
    monkeypatch.setattr(resources.broker, "start", AsyncMock())
    monkeypatch.setattr(resources.broker, "declare_exchange", AsyncMock())
    monkeypatch.setattr(resources.broker, "declare_queue", AsyncMock())
    connection = AsyncMock()
    if close_fails:
        connection.close.side_effect = OSError("broker close failed")
    monkeypatch.setattr(resources.broker, "_connection", connection)
    app = build_consumer(cast(Runtime, resources))
    with pytest.raises(OSError, match="broker close failed") if close_fails else nullcontext():
        async with app.start_lifespan_context():
            await asyncio.sleep(0)
    connection.close.assert_awaited_once()
    resources.close.assert_awaited_once()


@pytest.fixture
async def consumer_health(
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncGenerator[tuple[httpx2.AsyncClient, AsyncMock]]:
    from fast_ddd_adapter.messaging import create_broker

    from app.consumer import build_consumer

    resources = runtime()
    resources.broker = create_broker("amqp://guest:guest@localhost/")
    ping = AsyncMock(return_value=True)
    monkeypatch.setattr(resources.broker, "ping", ping)
    app = build_consumer(cast(Runtime, resources))
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://consumer.test"
    ) as client:
        yield client, ping


async def test_consumer_probe_keeps_status_and_head_semantics(
    consumer_health: tuple[httpx2.AsyncClient, AsyncMock],
) -> None:
    client, ping = consumer_health
    for method in ("GET", "HEAD"):
        healthy = await client.request(method, "/health/live")
        assert healthy.status_code == 204
        assert healthy.content == b""
        assert not healthy.headers

    ping.return_value = False
    unhealthy = await client.get("/health/live")
    assert unhealthy.status_code == 500
    assert unhealthy.headers["Content-Type"] == "application/problem+json"
    assert unhealthy.json() == {
        "type": "/problems/server.internal_error",
        "title": "Internal server error",
        "status": 500,
        "code": "server.internal_error",
        "params": {},
    }
    head = await client.head("/health/live")
    assert head.status_code == 500
    assert head.content == b""
    assert head.headers == unhealthy.headers
    assert ping.await_args_list == [call(5.0)] * 4


@pytest.mark.parametrize(
    ("method", "path", "status", "code", "title", "allow"),
    [
        ("GET", "/health/ready", 404, "request.route_not_found", "Route not found", None),
        ("GET", "/health/live/", 404, "request.route_not_found", "Route not found", None),
        (
            "POST",
            "/health/live",
            405,
            "request.method_not_allowed",
            "Method not allowed",
            "GET, HEAD",
        ),
    ],
)
async def test_consumer_probe_routing_errors_use_problem_details(
    consumer_health: tuple[httpx2.AsyncClient, AsyncMock],
    method: str,
    path: str,
    status: int,
    code: str,
    title: str,
    allow: str | None,
) -> None:
    client, ping = consumer_health
    response = await client.request(method, path)
    assert response.status_code == status
    assert response.headers["Content-Type"] == "application/problem+json"
    assert response.headers.get("Allow") == allow
    assert response.json() == {
        "type": f"/problems/{code}",
        "title": title,
        "status": status,
        "code": code,
        "params": {},
    }
    ping.assert_not_awaited()


async def test_consumer_probe_failure_logs_diagnostics_with_safe_problem(
    consumer_health: tuple[httpx2.AsyncClient, AsyncMock],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    client, ping = consumer_health
    failure = RuntimeError("broker failure diagnostic")
    ping.side_effect = failure
    monkeypatch.setattr(logging.getLogger("faststream"), "propagate", True)

    response = await client.get("/health/live")
    assert response.status_code == 500
    assert response.headers["Content-Type"] == "application/problem+json"
    assert response.json() == {
        "type": "/problems/server.internal_error",
        "title": "Internal server error",
        "status": 500,
        "code": "server.internal_error",
        "params": {},
    }
    assert any(record.exc_info and record.exc_info[1] is failure for record in caplog.records)

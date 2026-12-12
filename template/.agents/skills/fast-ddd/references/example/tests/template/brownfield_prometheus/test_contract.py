import asyncio
import gzip

import httpx2
import pytest
from fastapi import FastAPI
from sqlalchemy import create_engine
from sqlalchemy.pool import QueuePool

from .metrics import Metrics, Worker, create_app
from .support import AUTH, TOKEN, Samples, make_client, samples


async def test_scrape_wire() -> None:
    async with make_client(Metrics()) as client:
        for headers in ({}, {"Authorization": "Bearer wrong"}):
            denied = await client.get("/metrics", headers=headers)
            assert denied.status_code == 401
            assert denied.headers["www-authenticate"] == "Bearer"
            assert denied.content == b'{"detail":"Unauthorized"}'
            assert "content-encoding" not in denied.headers

        plain = await client.get("/metrics", headers={**AUTH, "Accept-Encoding": "identity"})
        assert plain.status_code == 200
        assert plain.headers["content-type"] == "text/plain; version=1.0.0; charset=utf-8"
        assert "content-encoding" not in plain.headers
        assert plain.headers["vary"] == "Accept-Encoding"
        assert b"# TYPE http_in_progress gauge" in plain.content
        async with client.stream(
            "GET", "/metrics", headers={**AUTH, "Accept-Encoding": "deflate, gzip"}
        ) as response:
            assert response.status_code == 200
            assert response.headers["content-type"] == plain.headers["content-type"]
            assert response.headers["content-encoding"] == "gzip"
            assert response.headers["vary"] == "Accept-Encoding"
            raw = b"".join([chunk async for chunk in response.aiter_raw()])
            assert len(raw) == int(response.headers["content-length"])
            assert gzip.decompress(raw) == plain.content


async def test_mounted_scrape_excludes_itself() -> None:
    parent = FastAPI()
    parent.mount("/svc", create_app(Metrics(), TOKEN, None))
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=parent), base_url="http://test/svc/"
    ) as client:
        assert (await samples(client))["http_in_progress", ()] == 0


async def test_failed_key_can_succeed_on_retry() -> None:
    metrics = Metrics()
    worker = Worker(metrics)
    calls: list[int] = []

    def handle() -> None:
        calls.append(1)
        if len(calls) == 1:
            raise ValueError("first attempt")

    with pytest.raises(ValueError, match="first attempt"):
        worker.process(1, handle)
    worker.process(1, handle)
    worker.process(1, handle)
    assert len(calls) == 2
    async with make_client(metrics) as client:
        values = await samples(client)
        assert values["worker_attempts_total", ()] == 3
        assert values["worker_results_total", (("result", "FAILED"),)] == 1
        assert values["worker_results_total", (("result", "DONE"),)] == 1
        assert values["worker_duration_seconds_count", ()] == 2


async def test_delivery_contract() -> None:
    metrics = Metrics()
    now = 0.0
    worker = Worker(metrics, clock=lambda: now)

    def finish() -> None:
        nonlocal now
        now += 0.125

    def fail() -> None:
        nonlocal now
        now += 0.5
        raise ValueError("failed")

    async with make_client(metrics) as client:
        baseline = await samples(client)
        created = {key: value for key, value in baseline.items() if key[0].endswith("_created")}

        assert set(created) == {
            ("worker_attempts_created", ()),
            ("worker_results_created", (("result", "DONE"),)),
            ("worker_results_created", (("result", "FAILED"),)),
            ("worker_duration_seconds_created", ()),
        }

        async def check(attempts: int, done: int, failed: int) -> None:
            expected: Samples = {
                **created,
                ("http_in_progress", ()): 0,
                ("worker_attempts_total", ()): attempts,
                ("worker_results_total", (("result", "DONE"),)): done,
                ("worker_results_total", (("result", "FAILED"),)): failed,
                ("worker_duration_seconds_count", ()): done + failed,
                ("worker_duration_seconds_sum", ()): done * 0.125 + failed * 0.5,
            }
            for le, value in (
                ("0.1", 0),
                ("0.25", done),
                ("0.5", done + failed),
                ("+Inf", done + failed),
            ):
                expected["worker_duration_seconds_bucket", (("le", le),)] = value
            assert await samples(client) == expected

        await check(0, 0, 0)
        for delivery in range(16):
            worker.process(delivery, finish)
        await check(16, 16, 0)
        with pytest.raises(ValueError, match="failed"):
            worker.process(16, fail)
        await check(17, 16, 1)
        worker.process(0, finish)
        await check(18, 16, 1)
        worker.process(1, finish)
        await check(19, 16, 1)
        worker.close()
        with pytest.raises(RuntimeError, match="closed"):
            worker.process(17, finish)
        await check(19, 16, 1)


@pytest.mark.parametrize("shared", [False, True])
async def test_two_factories_and_pool(shared: bool) -> None:
    engine = create_engine("sqlite://", poolclass=QueuePool)
    pool = engine.pool
    assert isinstance(pool, QueuePool)
    metrics = Metrics(pool)
    entered, release = asyncio.Event(), asyncio.Event()

    async def hold() -> None:
        with engine.connect():
            entered.set()
            await release.wait()

    async def fail() -> None:
        raise RuntimeError("aborted")

    async with (
        asyncio.timeout(10),
        make_client(metrics, hold) as first,
        make_client(metrics if shared else Metrics(), fail) as second,
    ):

        async def probe(used: int, idle: int) -> None:
            values = await samples(first, pool=True)
            assert pool.checkedout() == used == values["db_connections", (("state", "used"),)]
            assert pool.checkedin() == idle == values["db_connections", (("state", "idle"),)]
            assert values["http_in_progress", ()] == used
            assert (await samples(second, pool=shared))["http_in_progress", ()] == (
                used if shared else 0
            )

        try:
            async with asyncio.TaskGroup() as tasks:
                request = tasks.create_task(first.post("/work", headers=AUTH))
                await entered.wait()
                await probe(1, 0)
                release.set()
            assert request.result().status_code == 204
            await probe(0, 1)
            with pytest.raises(RuntimeError, match="aborted"):
                await second.post("/work", headers=AUTH)
            await probe(0, 1)
        finally:
            engine.dispose()
        await probe(0, 0)

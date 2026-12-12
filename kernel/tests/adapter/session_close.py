"""Shared ASGI workload for the short regression and the opt-in PostgreSQL experiment."""

import asyncio
from collections import Counter
from collections.abc import AsyncGenerator, Callable, Coroutine
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from time import perf_counter_ns
from typing import Any

import httpx2
from fastapi import FastAPI
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from sqlalchemy.pool import QueuePool

from fast_ddd_adapter.infrastructure import create_engine
from fast_ddd_adapter.session import SessionProvider

APP_NAME = "close-writers"
POOL_SIZE = 10
UPDATE_VERSION = text("UPDATE kernel_test_order SET version = version + 1 WHERE code = :key")
SELECT_VERSION = text("SELECT version FROM kernel_test_order WHERE code = :key")


async def close_session(close: Callable[[], Coroutine[Any, Any, None]], shielded: bool) -> None:
    if shielded:
        task = asyncio.create_task(close())
        await asyncio.shield(task)
    else:
        await close()


async def prepare(engine: AsyncEngine, count: int) -> None:
    async with engine.begin() as connection:
        await connection.execute(text("DELETE FROM kernel_test_order WHERE status = 'probe'"))
        await connection.execute(
            text(
                "INSERT INTO kernel_test_order (id, version, created_at, updated_at, code, status) "
                "SELECT gen_random_uuid(), 0, now(), now(), i::text, 'probe' "
                "FROM generate_series(0, :last) AS i"
            ),
            {"last": count - 1},
        )


@dataclass
class Sample:
    sql: list[str] = field(default_factory=list[str])
    cursor: list[int] = field(default_factory=list[int])
    started: int = 0
    http: int = 0
    acquire: int = 0
    commit: int = 0
    close: int = 0
    checkouts: int = 0
    checkins: int = 0
    in_use: int = 0
    returned_before_close: bool = False
    child: bool = False
    peer_progress: int = 0


current_sample = ContextVar[Sample]("sample")


@asynccontextmanager
async def writer_engine(url: str) -> AsyncGenerator[AsyncEngine]:
    engine = create_engine(url, application_name=APP_NAME, pool_size=POOL_SIZE, max_overflow=0)
    pool = engine.pool
    assert isinstance(pool, QueuePool)

    @event.listens_for(pool, "checkout")
    def checkout(*_args: Any) -> None:
        sample = current_sample.get()
        sample.checkouts += 1
        sample.in_use = pool.checkedout()

    @event.listens_for(pool, "checkin")
    def checkin(*_args: Any) -> None:
        current_sample.get().checkins += 1

    @event.listens_for(engine.sync_engine, "before_cursor_execute")
    def before(*args: Any) -> None:
        sample = current_sample.get()
        sample.sql.append(args[2])
        sample.started = perf_counter_ns()

    @event.listens_for(engine.sync_engine, "after_cursor_execute")
    def after(*_args: Any) -> None:
        sample = current_sample.get()
        sample.cursor.append(perf_counter_ns() - sample.started)

    try:
        yield engine
    finally:
        await engine.dispose()


def _app(writer: AsyncEngine, shielded: bool, samples: list[Sample]) -> FastAPI:
    class TimedSession(AsyncSession):
        async def commit(self) -> None:
            start = perf_counter_ns()
            await super().commit()
            current_sample.get().commit = perf_counter_ns() - start

        async def close(self) -> None:
            sample = current_sample.get()
            parent = asyncio.current_task()
            before = len(samples)
            sample.returned_before_close = sample.checkins == 1
            close = super().close

            async def finish() -> None:
                sample.child = asyncio.current_task() is not parent
                await close()

            start = perf_counter_ns()
            await close_session(finish, shielded)
            sample.close = perf_counter_ns() - start
            sample.peer_progress = len(samples) - before

    factory = async_sessionmaker[AsyncSession](
        writer, class_=TimedSession, expire_on_commit=False, autoflush=False
    )

    async def increment(key: int) -> int:
        provider = SessionProvider(factory)
        async with provider:
            start = perf_counter_ns()
            await provider.session.connection()
            current_sample.get().acquire = perf_counter_ns() - start
            await provider.session.execute(UPDATE_VERSION, {"key": str(key)})
            version = await provider.session.scalar(SELECT_VERSION, {"key": str(key)})
            assert isinstance(version, int)
            return version

    app = FastAPI()

    @app.post("/{key}")
    async def write(key: int) -> int:
        return await increment(key)

    return app


async def run_requests(
    reader: AsyncEngine, writer: AsyncEngine, keys: list[int], shielded: bool, batches: int
) -> list[Sample]:
    await prepare(reader, max(keys) + 1)
    samples: list[Sample] = []
    results: list[tuple[int, int]] = []

    app = _app(writer, shielded, samples)

    async def request(key: int) -> None:
        sample = Sample()
        token = current_sample.set(sample)
        try:
            start = perf_counter_ns()
            response = await client.post(f"/{key}")
            sample.http = perf_counter_ns() - start
            assert response.status_code == 200
            results.append((key, response.json()))
            samples.append(sample)
        finally:
            current_sample.reset(token)

    async def batch() -> None:
        async with asyncio.TaskGroup() as group:
            for key in keys:
                group.create_task(request(key))

    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://test"
    ) as client:
        for _ in range(batches):
            await batch()

    await _check_versions(reader, keys, batches, results)
    return samples


async def _check_versions(
    reader: AsyncEngine, keys: list[int], batches: int, results: list[tuple[int, int]]
) -> None:
    expected = {key: count * batches for key, count in Counter(keys).items()}
    assert sorted(results) == sorted(
        (key, version) for key, total in expected.items() for version in range(1, total + 1)
    )
    async with reader.connect() as connection:
        rows = await connection.execute(
            text("SELECT code, version FROM kernel_test_order WHERE status = 'probe'")
        )
        assert {int(code): version for code, version in rows} == expected

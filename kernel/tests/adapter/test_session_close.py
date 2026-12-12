import asyncio
from collections.abc import AsyncGenerator
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from sqlalchemy.pool import QueuePool

from fast_ddd_adapter.session import SessionNotActiveError, SessionProvider
from tests.adapter.session_close import (
    SELECT_VERSION,
    UPDATE_VERSION,
    Sample,
    close_session,
    current_sample,
    prepare,
    run_requests,
    writer_engine,
)

pytestmark = pytest.mark.usefixtures("session_factory")


@pytest.fixture
async def writer(database_url: str) -> AsyncGenerator[AsyncEngine]:
    async with writer_engine(database_url) as engine:
        yield engine


class _Probe:
    def __init__(self, boundary: str) -> None:
        self.operation = boundary.split("_")[0]
        self.failed = boundary in {"rollback", "close_after_error"}
        self.entered = asyncio.Event()
        self.release = asyncio.Event()
        self.failure = RuntimeError("business failure")
        self.cancelled: list[asyncio.CancelledError] = []
        self.events: list[str] = []
        self.closing: list[asyncio.Task[Any]] = []

    def expected_events(self) -> list[str]:
        prefix = ["rollback"] if self.failed else ["commit"]
        if self.operation == "commit":
            prefix.append("rollback")
        completed = [] if self.operation == "close" else ["closed"]
        return [*prefix, "close", *completed, "first", "second"]


def _provider(writer: AsyncEngine, probe: _Probe, shielded: bool) -> SessionProvider:
    async def gate(operation: str) -> None:
        probe.events.append(operation)
        if probe.operation == operation:
            probe.entered.set()
            await probe.release.wait()

    class ControlledSession(AsyncSession):
        async def commit(self) -> None:
            try:
                await gate("commit")
                await super().commit()
            except asyncio.CancelledError as error:
                probe.cancelled.append(error)
                raise

        async def rollback(self) -> None:
            await gate("rollback")
            await super().rollback()

        async def close(self) -> None:
            try:
                await close_session(self.finish, shielded)
            except asyncio.CancelledError as error:
                probe.cancelled.append(error)
                raise

        async def finish(self) -> None:
            task = asyncio.current_task()
            assert task is not None
            probe.closing.append(task)
            await gate("close")
            await super().close()
            probe.events.append("closed")

    return SessionProvider(async_sessionmaker(writer, class_=ControlledSession))


async def _transaction(provider: SessionProvider, probe: _Probe) -> BaseException:
    committed = probe.operation == "close" and not probe.failed

    async def first() -> None:
        with pytest.raises(SessionNotActiveError):
            _ = provider.session
        probe.events.append("first")

    async def second() -> None:
        probe.events.append("second")

    async def wrong_hook() -> None:
        probe.events.append("wrong")

    current_sample.set(Sample())
    try:
        async with provider:
            await provider.session.execute(UPDATE_VERSION, {"key": "0"})
            register = provider.after_commit if committed else provider.on_rollback
            other = provider.on_rollback if committed else provider.after_commit
            register(first)
            register(second)
            other(wrong_hook)
            if probe.failed:
                raise probe.failure
    except (RuntimeError, asyncio.CancelledError) as error:
        return error
    pytest.fail("expected the original exception")


async def _cancel_at_gate(
    provider: SessionProvider, probe: _Probe, pool: QueuePool, shielded: bool
) -> None:
    async with asyncio.TaskGroup() as group:
        request = group.create_task(_transaction(provider, probe))
        try:
            await probe.entered.wait()
            assert pool.checkedout() == (0 if probe.operation == "close" else 1)
            assert request.cancel()
            error = await request
            assert error is (probe.failure if probe.failed else probe.cancelled[0])
            assert not provider.is_active
            with pytest.raises(SessionNotActiveError):
                _ = provider.session
            assert len(probe.closing) == 1
            assert (probe.closing[0] is not request) == shielded
            assert probe.events == probe.expected_events()
        finally:
            probe.release.set()
            if probe.closing and probe.closing[0] is not request:
                await probe.closing[0]


@pytest.mark.parametrize("shielded", [False, True])
@pytest.mark.parametrize("boundary", ["commit", "rollback", "close", "close_after_error"])
async def test_cancel_at_transaction_boundary(
    writer: AsyncEngine, engine: AsyncEngine, boundary: str, shielded: bool
) -> None:
    probe = _Probe(boundary)
    provider = _provider(writer, probe, shielded)
    pool = writer.pool
    assert isinstance(pool, QueuePool)
    assert pool.checkedout() == 0
    await prepare(engine, 1)
    async with asyncio.timeout(10), engine.connect() as observer:
        baseline = asyncio.all_tasks()
        await _cancel_at_gate(provider, probe, pool, shielded)
        if shielded and probe.operation == "close":
            assert probe.events[-1] == "closed"
        assert pool.checkedout() == 0
        assert asyncio.all_tasks() <= baseline
        assert await observer.scalar(SELECT_VERSION, {"key": "0"}) == int(boundary == "close")


@pytest.mark.parametrize("keys", [[0], [0, 0, 0], [0, 1, 2], list(range(20))])
async def test_close_preserves_request_contract(
    engine: AsyncEngine, writer: AsyncEngine, keys: list[int]
) -> None:
    for shielded in (False, True):
        samples = await run_requests(engine, writer, keys, shielded, batches=1)
        assert len(samples) == len(keys)
        for sample in samples:
            assert sample.sql == [
                str(UPDATE_VERSION.compile(dialect=writer.dialect)),
                str(SELECT_VERSION.compile(dialect=writer.dialect)),
            ]
            assert sample.checkouts == sample.checkins == 1
            assert sample.returned_before_close
            assert sample.child == shielded

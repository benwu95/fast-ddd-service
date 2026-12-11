import asyncio
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from functools import partial
from typing import Literal

import pytest
from fast_ddd_adapter.controller import execute
from fast_ddd_adapter.session import SessionProvider, session_provider_scope
from sqlalchemy import Integer, column, select, table, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import AsyncAdaptedQueuePool, NullPool
from testcontainers.community.postgres import PostgresContainer

from .command import Write, stage_write, write_and_notify

ITEMS = (Write(1), Write(2), Write(3))
IDS = (1, 2, 3)

type Phase = Literal["before", "hook", "required"]
type Delivery = tuple[Phase, int]


@dataclass(frozen=True)
class Database:
    provider: SessionProvider
    writer_pool: AsyncAdaptedQueuePool
    observer: AsyncEngine

    async def visible_ids(self) -> tuple[int, ...]:
        ids = select(column("id", Integer)).select_from(table("recipe_write")).order_by("id")
        async with self.observer.connect() as connection:
            return tuple((await connection.scalars(ids)).all())


@pytest.fixture(scope="session")
def transaction_postgres() -> Iterator[PostgresContainer]:
    with PostgresContainer("postgres:18", driver="asyncpg") as container:
        yield container


@pytest.fixture
async def database(transaction_postgres: PostgresContainer) -> AsyncIterator[Database]:
    url = transaction_postgres.get_connection_url()
    writer = create_async_engine(url, pool_size=1, max_overflow=0, pool_timeout=3)
    observer = create_async_engine(url, poolclass=NullPool, isolation_level="READ COMMITTED")
    try:
        async with writer.begin() as connection:
            await connection.execute(
                text("CREATE TABLE IF NOT EXISTS recipe_account (id int PRIMARY KEY)")
            )
            await connection.execute(
                text("""
                CREATE TABLE IF NOT EXISTS recipe_write (
                    id int PRIMARY KEY,
                    account_id int NOT NULL REFERENCES recipe_account (id)
                        DEFERRABLE INITIALLY DEFERRED
                )
            """)
            )
            await connection.execute(text("TRUNCATE recipe_write, recipe_account"))
            await connection.execute(text("INSERT INTO recipe_account (id) VALUES (1)"))
        assert isinstance(writer.pool, AsyncAdaptedQueuePool)
        provider = SessionProvider(async_sessionmaker(writer, expire_on_commit=False))
        yield Database(provider, writer.pool, observer)
    finally:
        await observer.dispose()
        await writer.dispose()


class DeliveryError(Exception):
    pass


@dataclass(frozen=True)
class Observation:
    delivery: Delivery
    writer_checked_out: int
    provider_active: bool
    visible_ids: tuple[int, ...]


class Recorder:
    def __init__(
        self,
        database: Database,
        *,
        fail_at: Delivery | None = None,
        pause_at: Delivery | None = None,
    ) -> None:
        self.database = database
        self.fail_at = fail_at
        self.pause_at = pause_at
        self.error = DeliveryError(f"send failed at {fail_at}")
        self.paused = asyncio.Event()
        self.observations: list[Observation] = []
        self.delivered: list[Delivery] = []

    async def send(self, phase: Phase, item_id: int) -> None:
        delivery = (phase, item_id)
        self.observations.append(
            Observation(
                delivery,
                self.database.writer_pool.checkedout(),
                self.database.provider.is_active,
                await self.database.visible_ids(),
            )
        )
        if delivery == self.fail_at:
            raise self.error
        if delivery == self.pause_at:
            self.paused.set()
            await asyncio.Future[None]()
        self.delivered.append(delivery)

    @property
    def attempted(self) -> list[Delivery]:
        return [observation.delivery for observation in self.observations]

    async def run(self, items: tuple[Write, ...] = ITEMS) -> tuple[int, ...]:
        with session_provider_scope(self.database.provider):
            return await write_and_notify(
                items,
                notify_before_commit=partial(self.send, "before"),
                notify_best_effort=partial(self.send, "hook"),
                notify_required=partial(self.send, "required"),
            )

    async def stage(self, items: tuple[Write, ...]) -> tuple[int, ...]:
        return await stage_write(
            items,
            notify_before_commit=partial(self.send, "before"),
            notify_best_effort=partial(self.send, "hook"),
        )

    def assert_boundaries(self, committed: tuple[int, ...]) -> None:
        for step in self.observations:
            if step.delivery[0] == "before":
                assert step == Observation(step.delivery, 1, True, ())
            else:
                assert step == Observation(step.delivery, 0, False, committed)
        assert self.database.writer_pool.checkedout() == 0
        assert not self.database.provider.is_active


BEFORE: list[Delivery] = [("before", item_id) for item_id in IDS]
HOOKS: list[Delivery] = [("hook", item_id) for item_id in IDS]
REQUIRED: list[Delivery] = [("required", item_id) for item_id in IDS]


async def test_success_returns_after_all_three_policies(database: Database) -> None:
    recorder = Recorder(database)
    assert await recorder.run() == IDS
    assert recorder.attempted == recorder.delivered == BEFORE + HOOKS + REQUIRED
    assert await database.visible_ids() == IDS
    recorder.assert_boundaries(IDS)


@pytest.mark.parametrize("position", [1, 2])
async def test_operation_rollback_preserves_only_the_delivered_prefix(
    database: Database, position: int
) -> None:
    recorder = Recorder(database, fail_at=BEFORE[position - 1])
    with pytest.raises(DeliveryError) as raised:
        await recorder.run()

    assert raised.value is recorder.error
    assert recorder.attempted == BEFORE[:position]
    assert recorder.delivered == BEFORE[: position - 1]
    assert await database.visible_ids() == ()
    recorder.assert_boundaries(())


async def test_deferred_postgresql_failure_rolls_back_at_commit(database: Database) -> None:
    recorder = Recorder(database)
    with pytest.raises(IntegrityError) as raised:
        await recorder.run((Write(1), Write(2, account_id=999), Write(3)))

    assert getattr(raised.value.orig, "sqlstate", None) == "23503"
    assert recorder.attempted == recorder.delivered == BEFORE
    assert await database.visible_ids() == ()
    recorder.assert_boundaries(())


@pytest.mark.parametrize("commit_outer", [True, False])
async def test_savepoint_hooks_wait_for_outer_commit_and_follow_rollback(
    database: Database, commit_outer: bool
) -> None:
    recorder = Recorder(database)
    inner_error = RuntimeError("roll back the savepoint")
    outer_error = RuntimeError("roll back the outer transaction")

    async def rolled_back_write() -> None:
        await recorder.stage((Write(2),))
        raise inner_error

    async def outer() -> tuple[int, ...]:
        kept = await execute(lambda: recorder.stage((Write(1),)))
        assert recorder.attempted == [("before", 1)]
        assert await database.visible_ids() == ()
        with pytest.raises(RuntimeError) as raised:
            await execute(rolled_back_write)
        assert raised.value is inner_error
        assert recorder.attempted == BEFORE[:2]
        assert await database.visible_ids() == ()
        if not commit_outer:
            raise outer_error
        return kept

    with session_provider_scope(database.provider):
        if commit_outer:
            assert await execute(outer) == (1,)
        else:
            with pytest.raises(RuntimeError) as raised:
                await execute(outer)
            assert raised.value is outer_error

    committed = (1,) if commit_outer else ()
    expected = BEFORE[:2] + ([("hook", 1)] if commit_outer else [])
    assert recorder.attempted == recorder.delivered == expected
    assert await database.visible_ids() == committed
    recorder.assert_boundaries(committed)


async def test_outer_command_rejects_an_active_provider(database: Database) -> None:
    recorder = Recorder(database)
    with (
        session_provider_scope(database.provider),
        pytest.raises(RuntimeError, match="outermost transaction"),
    ):
        await execute(recorder.run)

    assert recorder.attempted == recorder.delivered == []
    assert await database.visible_ids() == ()
    recorder.assert_boundaries(())


@pytest.mark.parametrize("position", [1, 2])
async def test_required_error_reaches_caller_and_stops_following_calls(
    database: Database, position: int
) -> None:
    recorder = Recorder(database, fail_at=REQUIRED[position - 1])
    with pytest.raises(DeliveryError) as raised:
        await recorder.run()

    assert raised.value is recorder.error
    assert recorder.attempted == BEFORE + HOOKS + REQUIRED[:position]
    assert recorder.delivered == BEFORE + HOOKS + REQUIRED[: position - 1]
    assert await database.visible_ids() == IDS
    recorder.assert_boundaries(IDS)


@pytest.mark.parametrize("position", [1, 2])
async def test_default_hook_error_is_logged_and_later_calls_run(
    database: Database, position: int, caplog: pytest.LogCaptureFixture
) -> None:
    failed = HOOKS[position - 1]
    recorder = Recorder(database, fail_at=failed)
    assert await recorder.run() == IDS

    assert recorder.attempted == BEFORE + HOOKS + REQUIRED
    assert recorder.delivered == [delivery for delivery in recorder.attempted if delivery != failed]
    (record,) = [
        record
        for record in caplog.records
        if record.name == "fast_ddd_adapter.session"
        and record.message == "after-commit hook failed"
    ]
    assert record.exc_info is not None
    assert record.exc_info[1] is recorder.error
    assert await database.visible_ids() == IDS
    recorder.assert_boundaries(IDS)


@pytest.mark.parametrize("phase", ["hook", "required"])
@pytest.mark.parametrize("position", [1, 2])
async def test_task_cancellation_reaches_caller_and_stops_following_calls(
    database: Database, phase: Phase, position: int
) -> None:
    recorder = Recorder(database, pause_at=(phase, position))
    async with asyncio.timeout(10), asyncio.TaskGroup() as group:
        task = group.create_task(recorder.run())
        await recorder.paused.wait()
        assert task.cancel("delivery interrupted")
        with pytest.raises(asyncio.CancelledError, match="delivery interrupted"):
            await task
        assert task.cancelled()

    calls = HOOKS if phase == "hook" else REQUIRED
    previous = BEFORE if phase == "hook" else BEFORE + HOOKS
    assert recorder.attempted == previous + calls[:position]
    assert recorder.delivered == previous + calls[: position - 1]
    assert await database.visible_ids() == IDS
    recorder.assert_boundaries(IDS)

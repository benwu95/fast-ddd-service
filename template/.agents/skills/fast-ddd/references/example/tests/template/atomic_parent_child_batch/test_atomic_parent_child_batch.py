import asyncio
from typing import Literal, cast

import pytest
from fast_ddd_adapter.session import (
    SessionProvider,
    current_session_provider,
    session_provider_scope,
)
from fast_ddd_adapter.testing import count_statements
from redis.exceptions import TimeoutError as RedisTimeoutError
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .command import (
    ATTEMPT_TTL_SECONDS,
    MAX_ITEMS,
    MAX_KEY,
    Marker,
    RequestConflictError,
    create_parent_batch,
)
from .conftest import BatchRow, Exercise, Notification, read_rows

ITEMS = (3, 1, 2)
KEY = "atomic-batch:7:42"


def expected_rows(parent_id: int, organization_id: int = 7) -> tuple[BatchRow, ...]:
    return (
        ("child", parent_id, 1, None),
        ("child", parent_id, 2, None),
        ("child", parent_id, 3, None),
        ("parent", parent_id, organization_id, 42),
        ("result", parent_id, 1, None),
        ("result", parent_id, 2, None),
        ("result", parent_id, 3, None),
    )


async def test_commits_all_rows_before_notification(exercise: Exercise) -> None:
    staged: list[tuple[BatchRow, ...]] = []

    async def before_commit(session: AsyncSession) -> None:
        staged.append(await read_rows(session))
        assert await exercise.visible_rows() == ()
        assert await exercise.redis.get(KEY) == b"attempted"
        assert exercise.notification_calls == []

    parent_id = await exercise.create(ITEMS, before_commit=before_commit)

    rows = expected_rows(parent_id)
    assert staged == [rows]
    assert await exercise.visible_rows() == rows
    assert exercise.notification_calls == [parent_id]
    assert exercise.notifications == [Notification(parent_id, False, rows)]


@pytest.mark.parametrize("failure", ["dml", "commit"])
async def test_rollback_and_retry_with_redis_marker(
    exercise: Exercise, failure: Literal["dml", "commit"]
) -> None:
    if failure == "dml":
        break_write = """
            ALTER TABLE recipe_batch_result ADD CONSTRAINT reject_item CHECK (item_id <> 2)
        """
        repair_write = "ALTER TABLE recipe_batch_result DROP CONSTRAINT reject_item"
        sqlstate = "23514"
    else:
        break_write = "DELETE FROM recipe_batch_allowed_item WHERE id = 2"
        repair_write = "INSERT INTO recipe_batch_allowed_item (id) VALUES (2)"
        sqlstate = "23503"
    async with exercise.writer.begin() as connection:
        await connection.execute(text(break_write))

    commit_rows: list[tuple[BatchRow, ...]] = []

    async def before_commit(session: AsyncSession) -> None:
        commit_rows.append(await read_rows(session))

    with pytest.raises(IntegrityError) as raised:
        await exercise.create(ITEMS, before_commit=before_commit)

    assert getattr(raised.value.orig, "sqlstate", None) == sqlstate
    if failure == "commit":
        (staged,) = commit_rows
        (parent,) = (row for row in staged if row[0] == "parent")
        assert staged == expected_rows(parent[1])
    else:
        assert commit_rows == []
    assert await exercise.visible_rows() == ()
    assert exercise.notification_calls == []
    assert await exercise.redis.get(KEY) == b"attempted"
    assert 0 < await exercise.redis.pttl(KEY) <= ATTEMPT_TTL_SECONDS * 1_000

    assert await exercise.redis.pexpire(KEY, 15_000)
    async with exercise.writer.begin() as connection:
        await connection.execute(text(repair_write))
    parent_id = await exercise.create(ITEMS)

    assert exercise.marker_calls == [KEY, KEY]
    assert await exercise.redis.get(KEY) == b"attempted"
    assert 0 < await exercise.redis.pttl(KEY) <= 15_000
    assert await exercise.visible_rows() == expected_rows(parent_id)
    assert exercise.notification_calls == [parent_id]


async def test_lost_redis_acknowledgment_allows_retry(exercise: Exercise) -> None:
    async def lose_acknowledgment(key: str) -> None:
        await exercise.mark(key)
        raise RedisTimeoutError("simulated timeout after Redis accepted SET")

    with pytest.raises(RedisTimeoutError, match="Redis accepted SET"):
        await exercise.create(ITEMS, marker=lose_acknowledgment)

    assert await exercise.visible_rows() == ()
    assert await exercise.redis.get(KEY) == b"attempted"
    assert exercise.notification_calls == []
    parent_id = await exercise.create(ITEMS)
    assert await exercise.visible_rows() == expected_rows(parent_id)
    assert exercise.notification_calls == [parent_id]


@pytest.mark.parametrize(
    ("organization_id", "request_key", "items"),
    [
        (0, 42, ITEMS),
        (7, MAX_KEY + 1, ITEMS),
        (7, 42, ()),
        (7, 42, tuple(range(1, MAX_ITEMS + 2))),
        (7, 42, (1, 1)),
        (7, 42, (MAX_KEY + 1,)),
        (7, 42, (True,)),
    ],
)
async def test_invalid_inputs_do_not_reach_postgres_or_redis(
    exercise: Exercise, organization_id: int, request_key: int, items: tuple[int, ...]
) -> None:
    with (
        count_statements(exercise.writer) as sql,
        pytest.raises(ValueError, match=r"keys must|batch must|item IDs"),
    ):
        await exercise.create(items, organization_id=organization_id, request_key=request_key)

    assert sql.count == 0
    assert exercise.marker_calls == []
    assert exercise.notification_calls == []


async def test_rejects_a_nested_transaction(exercise: Exercise) -> None:
    async def unexpected_notification(parent_id: int) -> None:
        pytest.fail(f"Unexpected notification for parent {parent_id}")

    provider = SessionProvider(async_sessionmaker(exercise.writer))
    with session_provider_scope(provider), count_statements(exercise.writer) as sql:
        async with provider:
            with pytest.raises(RuntimeError, match="outermost transaction"):
                await create_parent_batch(
                    7, 42, ITEMS, mark_attempt=exercise.mark, notify=unexpected_notification
                )

    assert sql.count == 0
    assert exercise.marker_calls == []


async def test_lock_and_write_statement_order_is_constant(exercise: Exercise) -> None:
    for size in (1, 50, MAX_ITEMS):
        items = tuple(range(size, 0, -1))
        with count_statements(exercise.writer) as sql:
            await exercise.create(items, request_key=size)
        statements = [" ".join(statement.split()) for statement in sql.statements]
        lock, replay, parent, children, results = statements
        assert lock.startswith("SELECT pg_advisory_xact_lock(")
        assert replay.startswith("SELECT id, item_ids FROM recipe_batch_parent")
        assert parent.startswith("INSERT INTO recipe_batch_parent")
        assert parent.endswith("RETURNING id")
        assert children.startswith("INSERT INTO recipe_batch_child")
        assert children.endswith("ORDER BY item_id")
        assert results.startswith("INSERT INTO recipe_batch_result")
        assert results.endswith("ORDER BY item_id")


async def _wait_for_same_key_lock(exercise: Exercise, blocker: int) -> int:
    async with exercise.observer.connect() as connection:
        while True:
            pid = await connection.scalar(
                text("""
                    SELECT pid FROM pg_locks
                    WHERE locktype = 'advisory' AND NOT granted
                      AND classid = 7 AND objid = 42 AND objsubid = 2
                      AND :blocker = ANY(pg_blocking_pids(pid))
                """),
                {"blocker": blocker},
            )
            if pid is not None:
                return cast(int, pid)
            await asyncio.sleep(0.01)


@pytest.mark.parametrize("outcome", ["replay", "conflict", "rollback"])
async def test_concurrent_same_key_uses_one_committed_parent(
    exercise: Exercise, outcome: Literal["replay", "conflict", "rollback"]
) -> None:
    first_locked: asyncio.Future[int] = asyncio.get_running_loop().create_future()
    release = asyncio.Event()

    async def pause_first_after_redis(key: str) -> None:
        await exercise.mark(key)
        session = current_session_provider().session
        assert await read_rows(session) == ()
        pid = await session.scalar(text("SELECT pg_backend_pid()"))
        assert isinstance(pid, int)
        first_locked.set_result(pid)
        await release.wait()

    async def attempt(
        items: tuple[int, ...], marker: Marker | None = None
    ) -> int | IntegrityError | RequestConflictError:
        try:
            return await exercise.create(items, marker=marker)
        except (IntegrityError, RequestConflictError) as error:
            return error

    first_items = (1, 101) if outcome == "rollback" else ITEMS
    second_items = (1, 2) if outcome == "conflict" else (1, 2, 3)
    async with asyncio.timeout(8), asyncio.TaskGroup() as tasks:
        first = tasks.create_task(attempt(first_items, pause_first_after_redis))
        blocker = await first_locked
        second = tasks.create_task(attempt(second_items))
        waiter = await _wait_for_same_key_lock(exercise, blocker)
        assert waiter != blocker
        assert await exercise.visible_rows() == ()
        assert exercise.marker_calls == [KEY]
        assert await exercise.redis.pexpire(KEY, 15_000)
        release.set()

    first_result, second_result = first.result(), second.result()
    if outcome == "rollback":
        assert isinstance(first_result, IntegrityError)
        assert getattr(first_result.orig, "sqlstate", None) == "23503"
        assert isinstance(second_result, int)
        assert exercise.marker_calls == [KEY, KEY]
        parent_id = second_result
    else:
        assert isinstance(first_result, int)
        parent_id = first_result
        assert exercise.marker_calls == [KEY]
        if outcome == "conflict":
            assert isinstance(second_result, RequestConflictError)
        else:
            assert second_result == first_result
    assert await exercise.visible_rows() == expected_rows(parent_id)
    assert exercise.notification_calls == [parent_id]
    assert exercise.notifications == [Notification(parent_id, False, expected_rows(parent_id))]
    assert await exercise.redis.get(KEY) == b"attempted"
    assert 0 < await exercise.redis.pttl(KEY) <= 15_000


async def test_scope_is_part_of_the_request_key(exercise: Exercise) -> None:
    first = await exercise.create(ITEMS)
    second = await exercise.create(ITEMS, organization_id=MAX_KEY)

    assert second != first
    assert await exercise.create(ITEMS, organization_id=MAX_KEY) == second
    assert await exercise.visible_rows() == tuple(
        sorted(expected_rows(first) + expected_rows(second, MAX_KEY))
    )
    assert exercise.notification_calls == [first, second]
    assert exercise.marker_calls == [KEY, f"atomic-batch:{MAX_KEY}:42"]


async def test_replay_can_finish_while_notification_is_pending(exercise: Exercise) -> None:
    notification_started = asyncio.Event()
    release = asyncio.Event()

    async def wait_in_notification(_: int) -> None:
        notification_started.set()
        await release.wait()

    async with asyncio.timeout(8), asyncio.TaskGroup() as tasks:
        creator = tasks.create_task(exercise.create(ITEMS, notify=wait_in_notification))
        await notification_started.wait()
        assert await exercise.redis.pexpireat(KEY, 0)
        assert await exercise.redis.get(KEY) is None
        replay_id = await exercise.create(ITEMS)
        assert exercise.notification_calls == [replay_id]
        assert not creator.done()
        release.set()

    assert creator.result() == replay_id
    assert exercise.marker_calls == [KEY]
    assert await exercise.redis.get(KEY) is None

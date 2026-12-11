import asyncio
import json
from contextlib import AsyncExitStack
from dataclasses import asdict, dataclass
from time import perf_counter
from typing import cast

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from .diagnostics import (
    MIN_WAIT_MS,
    POLL_INTERVAL_SECONDS,
    WAIT_TIMEOUT_SECONDS,
    CursorCall,
    capture_cursor,
    observe_lock_wait,
)
from .support import db_clock, driver_error, insert_item, read_item
from .writers import ItemSnapshot, Writer, write_item, write_request


@dataclass(frozen=True)
class _Backend:
    pid: int
    xid: str


@dataclass(frozen=True)
class _WriteTrace:
    backend: _Backend
    checkout_start: float
    checkout_end: float
    cursor: CursorCall
    commit_start: float
    commit_end: float


async def _backend(connection: AsyncConnection) -> _Backend:
    row = (
        await connection.execute(text("SELECT pg_backend_pid(), pg_current_xact_id()::text"))
    ).one()
    return _Backend(cast(int, row[0]), cast(str, row[1]))


async def _ledger(connection: AsyncConnection) -> set[tuple[int, str, int, str]]:
    rows = await connection.execute(
        text("SELECT tenant_id, request_id, item_id, writer FROM legacy_write.ledger")
    )
    return {cast(tuple[int, str, int, str], tuple(row)) for row in rows}


async def _run_second_writer(
    database: AsyncEngine,
    writer: Writer,
    *,
    item: int,
    request: str,
    original: ItemSnapshot,
    expected: str,
    gate: tuple[asyncio.Future[_Backend], asyncio.Event] | None = None,
) -> _WriteTrace:
    checkout_start = perf_counter()
    async with database.connect() as connection:
        checkout_end = perf_counter()
        transaction = await connection.begin()
        backend = await _backend(connection)
        assert await read_item(connection, item=item) == original
        if gate is not None:
            ready, start = gate
            ready.set_result(backend)
            await start.wait()
        with capture_cursor(connection) as calls:
            outcome = await write_request(
                connection, writer, request=request, tenant=1, item=item, owner=101, quantity=99
            )
        assert outcome == expected
        (cursor,) = (call for call in calls if call.sql.lstrip().startswith("UPDATE "))
        commit_start = perf_counter()
        await transaction.commit()
        return _WriteTrace(
            backend, checkout_start, checkout_end, cursor, commit_start, perf_counter()
        )


@pytest.mark.parametrize(("first", "second"), [("v1", "v2"), ("v2", "v1")])
async def test_legacy_writer_lock_order(
    write_database: AsyncEngine, first: Writer, second: Writer
) -> None:
    async with write_database.begin() as connection:
        shared = await insert_item(connection, quantity=10)
        independent = await insert_item(connection, item=2, quantity=20)

    holder_checkout_start = perf_counter()
    async with AsyncExitStack() as connections:
        holder = await connections.enter_async_context(write_database.connect())
        holder_checkout_end = perf_counter()
        observer = await connections.enter_async_context(write_database.connect())
        holder_transaction = await holder.begin()
        holder_backend = await _backend(holder)
        observer_pid = await observer.scalar(text("SELECT pg_backend_pid()"))
        with capture_cursor(holder) as calls:
            assert (
                await write_request(
                    holder, first, request="first", tenant=1, item=1, owner=101, quantity=15
                )
                == "written"
            )
        (holder_cursor,) = (call for call in calls if call.sql.lstrip().startswith("UPDATE "))
        assert await read_item(observer) == shared
        assert await _ledger(holder) == {(1, "first", 1, first)}
        assert await _ledger(observer) == set()

        loop = asyncio.get_running_loop()
        waiter_ready: asyncio.Future[_Backend] = loop.create_future()
        waiter_start = asyncio.Event()
        async with asyncio.timeout(9), asyncio.TaskGroup() as tasks:
            waiter = tasks.create_task(
                _run_second_writer(
                    write_database,
                    second,
                    item=1,
                    request="waiter",
                    original=shared,
                    gate=(waiter_ready, waiter_start),
                    expected="denied",
                )
            )
            waiter_backend = await waiter_ready
            assert len({holder_backend.pid, waiter_backend.pid, observer_pid}) == 3
            update = await holder.execute(
                text("""
                    UPDATE legacy_write.inventory SET writable = false
                    WHERE tenant_id = :tenant AND item_id = :item
                    """),
                {"tenant": 1, "item": 1},
            )
            assert update.rowcount == 1
            waiter_start.set()
            paired_wait = await observe_lock_wait(
                observer, holder=holder_backend.pid, waiter=waiter_backend.pid
            )
            assert not waiter.done()

            other = await _run_second_writer(
                write_database,
                second,
                item=2,
                request="independent",
                original=independent,
                expected="written",
            )
            assert other.backend.pid not in {holder_backend.pid, waiter_backend.pid, observer_pid}
            visible_other = await read_item(observer, item=2)
            assert visible_other is not None
            assert visible_other.quantity == 99
            assert await read_item(observer) == shared
            assert await _ledger(observer) == {(1, "independent", 2, second)}
            assert not waiter.done()
            before_commit = await db_clock(observer)
            holder_commit_start = perf_counter()
            await holder_transaction.commit()
            holder_commit_end = perf_counter()
            shared_trace = await waiter

        assert paired_wait.sampled_at <= before_commit
        assert other.commit_end < holder_commit_start
        assert shared_trace.cursor.end is not None
        assert shared_trace.cursor.start <= holder_commit_start <= shared_trace.cursor.end
        assert shared_trace.cursor.end <= shared_trace.commit_start <= shared_trace.commit_end
        assert shared_trace.cursor.parameters == (99, 1, 1, 101)
        assert other.cursor.parameters == (99, 1, 2, 101)

        visible_shared = await read_item(observer)
        assert visible_shared is not None
        assert visible_shared.quantity == 15
        assert not visible_shared.writable
        expected_ledger = {(1, "first", 1, first), (1, "independent", 2, second)}
        assert await _ledger(observer) == expected_ledger
        assert await read_item(observer, item=2) == visible_other

        async with write_database.begin() as retry:
            assert (
                await write_request(
                    retry, first, request="independent", tenant=1, item=2, owner=101, quantity=105
                )
                == "duplicate"
            )
            assert await read_item(retry, item=2) == visible_other

            savepoint = await retry.begin_nested()
            provisional = await write_item(retry, first, tenant=1, item=2, owner=101, quantity=106)
            assert provisional is not None
            assert provisional.quantity == 106
            with pytest.raises(IntegrityError) as duplicate:
                await retry.execute(
                    text("""
                        INSERT INTO legacy_write.ledger (tenant_id, request_id, item_id, writer)
                        VALUES (:tenant, :request, :item, :writer)
                        """),
                    {"tenant": 1, "request": "independent", "item": 2, "writer": first},
                )
            await savepoint.rollback()
            native = driver_error(duplicate.value)
            assert getattr(native, "sqlstate", None) == "23505"
            assert getattr(native, "constraint_name", None) == "ledger_tenant_request_key"
            assert await read_item(retry, item=2) == visible_other
            assert (
                await write_request(
                    retry, first, request="after-error", tenant=1, item=2, owner=101, quantity=107
                )
                == "written"
            )
            assert await read_item(observer, item=2) == visible_other
            assert await _ledger(observer) == expected_ledger

        committed = await read_item(observer, item=2)
        assert committed is not None
        assert committed.quantity == 107
        assert await _ledger(observer) == expected_ledger | {(1, "after-error", 2, first)}
        assert await read_item(observer) == visible_shared
        holder_trace = _WriteTrace(
            holder_backend,
            holder_checkout_start,
            holder_checkout_end,
            holder_cursor,
            holder_commit_start,
            holder_commit_end,
        )
        print(
            json.dumps(
                {
                    "writer_order": [first, second],
                    "holder": asdict(holder_trace),
                    "waiter": asdict(shared_trace),
                    "independent": asdict(other),
                    "matched_wait": asdict(paired_wait),
                    "observed_wait_ms": paired_wait.observed_ms,
                    "minimum_wait_ms": MIN_WAIT_MS,
                    "poll_interval_ms": POLL_INTERVAL_SECONDS * 1000,
                    "observation_timeout_s": WAIT_TIMEOUT_SECONDS,
                    "expected_pairs_observed": "1/1",
                    "independent_committed_during_holder": "1/1",
                },
                default=str,
            )
        )

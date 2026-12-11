import asyncio
from time import perf_counter
from typing import cast

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from .conftest import RolloutDatabase
from .writers import Adjustment, WritePath, adjust_stock

_STOCK = text("""
    SELECT quantity, revision FROM write_rollout.stock
    WHERE tenant_id = 1 AND item_id = 1
    """)
_AUDIT = text("""
    SELECT quantity, revision FROM write_rollout.audit
    WHERE tenant_id = 1 AND item_id = 1
    ORDER BY revision
    """)
_MARKER = text("SELECT epoch FROM write_rollout.marker WHERE tenant_id = 1")

_WAIT = text("""
    SELECT extract(epoch FROM clock_timestamp() - waiting.waitstart)::double precision * 1000
    FROM pg_locks AS waiting
    JOIN pg_locks AS holding ON holding.locktype = 'transactionid'
        AND holding.transactionid = waiting.transactionid
        AND holding.pid = :holder AND holding.granted
    WHERE waiting.pid = :waiter AND waiting.locktype = 'transactionid'
        AND NOT waiting.granted AND waiting.waitstart IS NOT NULL
        AND :holder = ANY(pg_blocking_pids(:waiter))
    """)


async def _pid(connection: AsyncConnection) -> int:
    return cast(int, await connection.scalar(text("SELECT pg_backend_pid()")))


async def observe_wait(observer: AsyncConnection, *, holder: int, waiter: int) -> float:
    assert len({holder, waiter, await _pid(observer)}) == 3
    try:
        async with asyncio.timeout(5):
            while True:
                elapsed = await observer.scalar(_WAIT, {"holder": holder, "waiter": waiter})
                if elapsed is not None:
                    return cast(float, elapsed)
                await asyncio.sleep(0.01)
    except TimeoutError as exc:
        raise AssertionError(
            f"PostgreSQL did not observe waiter {waiter} blocked by {holder}"
        ) from exc


async def _stock(connection: AsyncConnection) -> tuple[int, int]:
    return cast(tuple[int, int], tuple((await connection.execute(_STOCK)).one()))


async def _audit(connection: AsyncConnection) -> list[tuple[int, int]]:
    return [cast(tuple[int, int], tuple(row)) for row in await connection.execute(_AUDIT)]


@pytest.mark.parametrize(("first", "second"), [("legacy", "function"), ("function", "legacy")])
async def test_both_lock_orders(
    rollout_database: RolloutDatabase, first: WritePath, second: WritePath
) -> None:
    db = rollout_database
    holder_engine = db.legacy if first == "legacy" else db.runtime
    waiter_engine = db.legacy if second == "legacy" else db.runtime
    async with (
        holder_engine.connect() as holder,
        waiter_engine.connect() as waiter,
        db.migrator.connect() as observer,
    ):
        hold_tx = await holder.begin()
        wait_tx = await waiter.begin()
        holder_pid = await _pid(holder)
        waiter_pid = await _pid(waiter)

        assert await adjust_stock(holder, first, tenant_id=1, item_id=1, delta=5) == Adjustment(
            15, 1, 100
        )
        holder_returned = perf_counter()
        assert await _stock(observer) == (10, 0)
        assert await _audit(observer) == []
        async with asyncio.timeout(9), asyncio.TaskGroup() as tasks:
            waiter_started = perf_counter()
            pending = tasks.create_task(
                adjust_stock(waiter, second, tenant_id=1, item_id=1, delta=7)
            )
            observed_ms = await observe_wait(observer, holder=holder_pid, waiter=waiter_pid)
            assert not pending.done()
            commit_started = perf_counter()
            await hold_tx.commit()
            holder_committed = perf_counter()
            assert await pending == Adjustment(22, 2, 100)
            waiter_returned = perf_counter()

        assert await _stock(observer) == (15, 1)
        assert await _audit(observer) == [(15, 1)]
        await wait_tx.commit()
        assert await _stock(observer) == (22, 2)
        assert await _audit(observer) == [(15, 1), (22, 2)]
        print(
            f"holder={first} waiter={second} samples=1 "
            f"wait_floor_ms={observed_ms:.3f} "
            f"holder_hold_floor_ms={(commit_started - holder_returned) * 1000:.3f} "
            f"holder_commit_ms={(holder_committed - commit_started) * 1000:.3f} "
            f"waiter_call_ms={(waiter_returned - waiter_started) * 1000:.3f}"
        )


@pytest.mark.parametrize("path", ["legacy", "function"])
@pytest.mark.parametrize(
    "publish_before_read", [True, False], ids=["commit-before", "commit-after"]
)
async def test_read_committed_snapshot(
    rollout_database: RolloutDatabase, path: WritePath, publish_before_read: bool
) -> None:
    db = rollout_database
    writer_engine = db.legacy if path == "legacy" else db.runtime
    async with (
        db.migrator.connect() as blocker,
        db.migrator.connect() as publisher,
        db.migrator.connect() as observer,
        writer_engine.connect() as writer,
    ):
        blocking_tx = await blocker.begin()
        publishing_tx = await publisher.begin()
        writing_tx = await writer.begin()
        blocker_pid = await _pid(blocker)
        writer_pid = await _pid(writer)
        assert await _pid(publisher) not in {blocker_pid, writer_pid, await _pid(observer)}
        assert await writer.scalar(text("SHOW transaction_isolation")) == "read committed"

        await blocker.execute(text(f"{_STOCK.text} FOR UPDATE"))
        async with asyncio.timeout(9), asyncio.TaskGroup() as tasks:
            pending = tasks.create_task(adjust_stock(writer, path, tenant_id=1, item_id=1, delta=2))
            await observe_wait(observer, holder=blocker_pid, waiter=writer_pid)
            assert not pending.done()
            await publisher.execute(
                text("UPDATE write_rollout.marker SET epoch = 200 WHERE tenant_id = 1")
            )
            assert await publisher.scalar(_MARKER) == 200
            assert await observer.scalar(_MARKER) == 100
            if publish_before_read:
                await publishing_tx.commit()
                assert await observer.scalar(_MARKER) == 200

            await blocking_tx.commit()
            expected = 200 if publish_before_read else 100
            assert await pending == Adjustment(12, 1, expected)

        if not publish_before_read:
            assert await observer.scalar(_MARKER) == 100
            await publishing_tx.commit()
        assert await observer.scalar(_MARKER) == 200
        assert await _stock(observer) == (10, 0)
        assert await _audit(observer) == []
        await writing_tx.commit()
        assert await _stock(observer) == (12, 1)
        assert await _audit(observer) == [(12, 1)]

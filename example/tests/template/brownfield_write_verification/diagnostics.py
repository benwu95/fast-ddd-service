import asyncio
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from time import perf_counter
from typing import cast

from sqlalchemy import Integer, bindparam, event, text
from sqlalchemy.ext.asyncio import AsyncConnection


@dataclass
class CursorCall:
    sql: str
    parameters: tuple[object, ...]
    start: float
    end: float | None = None


@contextmanager
def capture_cursor(connection: AsyncConnection) -> Generator[list[CursorCall]]:
    calls: list[CursorCall] = []

    def before(
        _conn: object, _cursor: object, sql: str, parameters: object, _ctx: object, many: bool
    ) -> None:
        assert not many
        assert isinstance(parameters, tuple)
        calls.append(CursorCall(sql, cast(tuple[object, ...], parameters), perf_counter()))

    def after(*_args: object) -> None:
        calls[-1].end = perf_counter()

    target = connection.sync_connection
    event.listen(target, "before_cursor_execute", before)
    event.listen(target, "after_cursor_execute", after)
    try:
        yield calls
    finally:
        event.remove(target, "after_cursor_execute", after)
        event.remove(target, "before_cursor_execute", before)


POLL_INTERVAL_SECONDS = 0.01
WAIT_TIMEOUT_SECONDS = 5
MIN_WAIT_MS = 25
_WAIT = text("""
    SELECT waiting.transactionid::text AS lock_xid, waiting.waitstart,
        clock_timestamp() AS sampled_at
    FROM pg_locks AS waiting
    JOIN pg_locks AS holding ON holding.locktype = 'transactionid'
        AND holding.transactionid = waiting.transactionid
        AND holding.pid = :holder AND holding.granted
    WHERE waiting.pid = :waiter AND waiting.locktype = 'transactionid'
        AND NOT waiting.granted AND waiting.waitstart IS NOT NULL
        AND :holder = ANY(pg_blocking_pids(:waiter))
    """).bindparams(bindparam("holder", type_=Integer), bindparam("waiter", type_=Integer))


@dataclass(frozen=True)
class LockWait:
    lock_xid: str
    wait_start: datetime
    sampled_at: datetime
    samples: int

    @property
    def observed_ms(self) -> float:
        return (self.sampled_at - self.wait_start).total_seconds() * 1000


async def observe_lock_wait(observer: AsyncConnection, *, holder: int, waiter: int) -> LockWait:
    samples = 0
    try:
        async with asyncio.timeout(WAIT_TIMEOUT_SECONDS):
            while True:
                row = (
                    await observer.execute(_WAIT, {"holder": holder, "waiter": waiter})
                ).one_or_none()
                samples += 1
                if row is not None:
                    evidence = LockWait(
                        cast(str, row.lock_xid),
                        cast(datetime, row.waitstart),
                        cast(datetime, row.sampled_at),
                        samples,
                    )
                    if evidence.observed_ms >= MIN_WAIT_MS:
                        return evidence
                await asyncio.sleep(POLL_INTERVAL_SECONDS)
    except TimeoutError as exc:
        raise AssertionError(
            f"No paired wait >= {MIN_WAIT_MS} ms sampled after {samples} polls "
            f"for waiter={waiter}, holder={holder}"
        ) from exc

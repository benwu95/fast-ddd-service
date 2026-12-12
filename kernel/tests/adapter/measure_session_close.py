"""Explicit pytest target only. See docs/session-close/ for the recording command."""

import asyncio
import json
import platform
from collections import Counter
from importlib.metadata import version
from itertools import product
from math import ceil

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from tests.adapter.session_close import APP_NAME, POOL_SIZE, Sample, run_requests, writer_engine

LOADS = {
    "single": [0],
    "hot": [0] * 10,
    "independent": list(range(10)),
    "pressure": list(range(20)),
}
REQUESTS = 100
ROUNDS = 4


async def _observe(connection: AsyncConnection, done: asyncio.Event) -> dict[str, object]:
    query = text(
        "SELECT wait_event FROM pg_stat_activity WHERE application_name = :name "
        "AND datname = current_database() AND wait_event_type = 'Lock'"
    )
    polls = hits = peak = 0
    events: Counter[str] = Counter()
    while not done.is_set():
        waits = (await connection.scalars(query, {"name": APP_NAME})).all()
        polls += 1
        hits += bool(waits)
        peak = max(peak, len(waits))
        events.update(waits)
    return {"polls": polls, "with_lock": hits, "max_waiters": peak, "events": events}


def _ms(values: list[int]) -> list[float]:
    values.sort()
    return [round(values[ceil(len(values) * p / 100) - 1] / 1e6, 4) for p in (50, 95, 99, 100)]


def _summarize(samples: list[Sample]) -> dict[str, object]:
    return {
        "n": len(samples),
        "http": _ms([s.http for s in samples]),
        "acquire": _ms([s.acquire for s in samples]),
        "update": _ms([s.cursor[0] for s in samples]),
        "select": _ms([s.cursor[1] for s in samples]),
        "commit": _ms([s.commit for s in samples]),
        "close": _ms([s.close for s in samples]),
        "checkouts": sum(s.checkouts for s in samples),
        "checkins": sum(s.checkins for s in samples),
        "peak_in_use": max(s.in_use for s in samples),
        "returned_before_close": sum(s.returned_before_close for s in samples),
        "child": sum(s.child for s in samples),
        "close_with_peer_completion": sum(s.peer_progress > 0 for s in samples),
    }


async def _measure(
    engine: AsyncEngine,
    writer: AsyncEngine,
    observer: AsyncConnection,
    keys: list[int],
    shielded: bool,
) -> dict[str, object]:
    done = asyncio.Event()
    async with asyncio.TaskGroup() as group:
        observation = group.create_task(_observe(observer, done))
        try:
            samples = await run_requests(
                engine, writer, keys, shielded, batches=REQUESTS // len(keys)
            )
        finally:
            done.set()
    return {**_summarize(samples), "server": observation.result()}


@pytest.mark.usefixtures("session_factory")
async def test_measure_close(database_url: str, engine: AsyncEngine) -> None:
    async with writer_engine(database_url) as writer, engine.connect() as observer:
        await observer.execution_options(isolation_level="AUTOCOMMIT")
        header = {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "postgres": await observer.scalar(text("SHOW server_version")),
            "packages": {
                name: version(name) for name in ("sqlalchemy", "asyncpg", "httpx2", "fastapi")
            },
            "pool_size": POOL_SIZE,
            "max_overflow": 0,
            "ms": ["p50", "p95", "p99", "max"],
        }
        print(json.dumps(header))
        for shielded in (False, True):
            await run_requests(engine, writer, LOADS["pressure"], shielded, batches=2)
        for number, (load, keys) in product(range(1, ROUNDS + 1), LOADS.items()):
            order = (False, True) if number % 2 else (True, False)
            for position, shielded in enumerate(order, start=1):
                row = {
                    "round": number,
                    "load": load,
                    "concurrency": len(keys),
                    "position": position,
                    "mode": "shielded" if shielded else "direct",
                    **await _measure(engine, writer, observer, keys, shielded),
                }
                print(json.dumps(row))

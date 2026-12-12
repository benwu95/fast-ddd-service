import asyncio
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from typing import cast
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from testcontainers.community.postgres import PostgresContainer

ORG = UUID(int=1)
OTHER = UUID(int=2)

type Rows = list[tuple[str, int | None, int]]

_SCHEMA = (
    "CREATE TABLE allowed_job (id integer PRIMARY KEY)",
    """
    CREATE TABLE work_item (
        organization_id uuid, resource_id integer, part integer,
        status text NOT NULL DEFAULT 'pending',
        job_id integer REFERENCES allowed_job (id) DEFERRABLE INITIALLY DEFERRED,
        writes integer NOT NULL DEFAULT 0,
        PRIMARY KEY (organization_id, resource_id, part)
    )
    """,
)


@dataclass(frozen=True)
class Database:
    dsn: str
    observer: AsyncEngine

    async def rows(self, org: UUID = ORG, resource: int = 1) -> Rows:
        async with self.observer.connect() as connection:
            result = await connection.execute(
                text("""
                    SELECT status, job_id, writes FROM work_item
                    WHERE organization_id = :org AND resource_id = :resource ORDER BY part
                """),
                {"org": org, "resource": resource},
            )
            return [cast(tuple[str, int | None, int], tuple(row)) for row in result]

    async def allow(self, job: int) -> None:
        async with self.observer.begin() as connection:
            await connection.execute(text("INSERT INTO allowed_job VALUES (:job)"), {"job": job})

    async def wait_for_locks(self, count: int) -> None:
        async with self.observer.connect() as connection:
            while True:
                await connection.execute(text("SELECT pg_stat_clear_snapshot()"))
                waiting = await connection.scalar(
                    text("""
                        SELECT count(*) FROM pg_stat_activity
                        WHERE application_name = 'sqs-recipe' AND wait_event_type = 'Lock'
                          AND cardinality(pg_blocking_pids(pid)) > 0
                    """)
                )
                if waiting == count:
                    return
                await asyncio.sleep(0.01)


@pytest.fixture(scope="session")
def sqs_postgres() -> Iterator[PostgresContainer]:
    with PostgresContainer("postgres:18", driver="asyncpg") as container:
        yield container


@pytest.fixture
async def db(sqs_postgres: PostgresContainer) -> AsyncIterator[Database]:
    dsn = sqs_postgres.get_connection_url()
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("DROP TABLE IF EXISTS work_item, allowed_job"))
            for statement in _SCHEMA:
                await connection.execute(text(statement))
            await connection.execute(
                text("""
                    INSERT INTO work_item (organization_id, resource_id, part)
                    SELECT :org, resource, part FROM generate_series(1, 2) resource
                    CROSS JOIN generate_series(0, 2) part
                """),
                [{"org": ORG}, {"org": OTHER}],
            )
            await connection.execute(text("INSERT INTO allowed_job VALUES (1), (2)"))
        yield Database(dsn, engine)
        async with engine.begin() as connection:
            assert (
                await connection.scalar(
                    text(
                        "SELECT count(*) FROM pg_stat_activity "
                        "WHERE application_name = 'sqs-recipe'"
                    )
                )
                == 0
            )
    finally:
        await engine.dispose()

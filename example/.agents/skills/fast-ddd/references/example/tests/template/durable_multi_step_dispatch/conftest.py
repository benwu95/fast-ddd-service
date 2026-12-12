import asyncio
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from typing import cast
from uuid import UUID

import pytest
from alembic import command
from alembic.config import Config
from fast_ddd_adapter.migrations import add_kernel_versions
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool
from testcontainers.community.postgres import PostgresContainer

ORGANIZATION = UUID(int=1)
OTHER_ORGANIZATION = UUID(int=2)
RECIPIENTS = ("recipient-a", "recipient-b")

_SCHEMA = (
    """
    CREATE TABLE IF NOT EXISTS recipe_balance (
        organization_id uuid PRIMARY KEY,
        total bigint NOT NULL DEFAULT 0,
        pending_recipients text[] NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS recipe_dispatch (
        id uuid PRIMARY KEY,
        organization_id uuid NOT NULL,
        command_key text NOT NULL,
        amount bigint NOT NULL,
        result_total bigint NOT NULL,
        recipients text[] NOT NULL,
        next_step integer NOT NULL DEFAULT 0 CHECK (next_step BETWEEN 0 AND 2),
        lease_token uuid,
        lease_until timestamptz,
        CHECK ((lease_token IS NULL) = (lease_until IS NULL)),
        UNIQUE (organization_id, command_key)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS recipe_balance_writes (organization_id uuid NOT NULL)
    """,
    """
    CREATE OR REPLACE FUNCTION record_recipe_balance_write() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        INSERT INTO recipe_balance_writes VALUES (NEW.organization_id);
        RETURN NEW;
    END
    $$
    """,
    """
    CREATE OR REPLACE TRIGGER recipe_balance_write AFTER UPDATE OF total ON recipe_balance
    FOR EACH ROW EXECUTE FUNCTION record_recipe_balance_write()
    """,
)


@dataclass(frozen=True)
class Checkpoint:
    id: UUID
    amount: int
    result_total: int
    recipients: tuple[str, ...]
    next_step: int
    lease_token: UUID | None


@dataclass(frozen=True)
class State:
    total: int
    pending_recipients: tuple[str, ...]
    writes: int
    checkpoints: tuple[Checkpoint, ...]
    jobs: tuple[tuple[str, str, bytes], ...]


@dataclass(frozen=True)
class Database:
    writer: AsyncEngine
    observer: AsyncEngine
    factory: async_sessionmaker[AsyncSession]
    queue_dsn: str

    async def state(self, organization_id: UUID = ORGANIZATION) -> State:
        scope = {"organization_id": organization_id}
        async with self.observer.begin() as connection:
            balance = (
                await connection.execute(
                    text(
                        "SELECT total, pending_recipients FROM recipe_balance "
                        "WHERE organization_id = :organization_id"
                    ),
                    scope,
                )
            ).one()
            writes = await connection.scalar(
                text(
                    "SELECT count(*) FROM recipe_balance_writes "
                    "WHERE organization_id = :organization_id"
                ),
                scope,
            )
            records = await connection.execute(
                text("""
                    SELECT id, amount, result_total, recipients, next_step, lease_token
                    FROM recipe_dispatch WHERE organization_id = :organization_id ORDER BY id
                """),
                scope,
            )
            jobs = await connection.execute(
                text("SELECT entrypoint, status::text, payload FROM pgqueuer ORDER BY id")
            )
            return State(
                cast(int, balance[0]),
                tuple(cast(list[str], balance[1])),
                cast(int, writes),
                tuple(
                    Checkpoint(
                        cast(UUID, row[0]),
                        cast(int, row[1]),
                        cast(int, row[2]),
                        tuple(cast(list[str], row[3])),
                        cast(int, row[4]),
                        cast(UUID | None, row[5]),
                    )
                    for row in records
                ),
                tuple(cast(tuple[str, str, bytes], tuple(row)) for row in jobs),
            )

    async def expire(self, dispatch_id: UUID) -> None:
        async with self.observer.begin() as connection:
            result = await connection.scalar(
                text("""
                    UPDATE recipe_dispatch SET lease_until = clock_timestamp() - interval '1 second'
                    WHERE id = :id AND lease_token IS NOT NULL RETURNING id
                """),
                {"id": dispatch_id},
            )
        assert result == dispatch_id

    async def wait_for_blocked_writer(self, blocker_pid: int) -> None:
        async with asyncio.timeout(5), self.observer.connect() as connection:
            for _ in range(500):
                blocked = await connection.scalar(
                    text("""
                        SELECT EXISTS (
                            SELECT FROM pg_stat_activity WHERE :pid = ANY(pg_blocking_pids(pid))
                        )
                    """),
                    {"pid": blocker_pid},
                )
                if blocked:
                    return
                await asyncio.sleep(0.01)
        pytest.fail("the second writer did not wait on the first PostgreSQL connection")


@pytest.fixture(scope="session")
def dispatch_postgres() -> Iterator[PostgresContainer]:
    with PostgresContainer("postgres:18", driver="asyncpg") as container:
        yield container


@pytest.fixture(scope="session")
async def dispatch_database_url(dispatch_postgres: PostgresContainer) -> str:
    dsn = dispatch_postgres.get_connection_url()
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", dsn.replace("%", "%%"))
    config.attributes["configure_logging"] = False
    add_kernel_versions(config)
    await asyncio.to_thread(command.upgrade, config, "fast_ddd@head")
    return dsn


@pytest.fixture
async def database(dispatch_database_url: str) -> AsyncIterator[Database]:
    writer = create_async_engine(
        dispatch_database_url,
        pool_size=2,
        max_overflow=0,
        pool_timeout=5,
        connect_args={"server_settings": {"lock_timeout": "8s", "statement_timeout": "10s"}},
    )
    observer = create_async_engine(
        dispatch_database_url, poolclass=NullPool, isolation_level="READ COMMITTED"
    )
    try:
        async with writer.begin() as connection:
            for ddl in _SCHEMA:
                await connection.execute(text(ddl))
            await connection.execute(
                text("TRUNCATE recipe_balance_writes, recipe_dispatch, recipe_balance, pgqueuer")
            )
            await connection.execute(
                text(
                    "INSERT INTO recipe_balance (organization_id, pending_recipients) "
                    "VALUES (:organization_id, :recipients)"
                ),
                [
                    {"organization_id": organization, "recipients": list(RECIPIENTS)}
                    for organization in (ORGANIZATION, OTHER_ORGANIZATION)
                ],
            )
        yield Database(
            writer,
            observer,
            async_sessionmaker(writer),
            dispatch_database_url.replace("postgresql+asyncpg://", "postgresql://", 1),
        )
    finally:
        await observer.dispose()
        await writer.dispose()

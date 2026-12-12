from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from typing import cast
from uuid import UUID

import pytest
from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncConnection,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from testcontainers.community.postgres import PostgresContainer
from testcontainers.core.container import DockerContainer
from testcontainers.core.wait_strategies import LogMessageWaitStrategy

from .stream import KEY


@pytest.fixture(scope="session")
def redis_server() -> Iterator[DockerContainer]:
    with (
        DockerContainer("redis:7.2")
        .with_exposed_ports(6379)
        .waiting_for(LogMessageWaitStrategy("Ready to accept connections")) as server
    ):
        yield server


@pytest.fixture
async def client(redis_server: DockerContainer) -> AsyncIterator[Redis]:
    async with Redis(
        host=redis_server.get_container_host_ip(),
        port=int(redis_server.get_exposed_port(6379)),
        decode_responses=True,
        protocol=2,
        socket_connect_timeout=2,
        socket_timeout=2,
        retry=Retry(NoBackoff(), 0),
    ) as redis:
        await redis.delete(KEY, "postings")
        yield redis


@dataclass(frozen=True)
class Database:
    factory: async_sessionmaker[AsyncSession]
    observer: AsyncConnection

    async def rows(self) -> list[tuple[UUID, UUID, int]]:
        result = await self.observer.execute(
            text("SELECT organization_id, event_id, delta FROM ledger ORDER BY 1, 2")
        )
        return [cast(tuple[UUID, UUID, int], tuple(row)) for row in result]


@pytest.fixture(scope="session")
def stream_postgres() -> Iterator[PostgresContainer]:
    with PostgresContainer("postgres:18", driver="asyncpg") as postgres:
        yield postgres


@pytest.fixture
async def database(stream_postgres: PostgresContainer) -> AsyncIterator[Database]:
    engine = create_async_engine(
        stream_postgres.get_connection_url(),
        connect_args={"server_settings": {"statement_timeout": "5s"}},
    )
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text("""
                CREATE TABLE IF NOT EXISTS ledger (
                    organization_id uuid NOT NULL,
                    event_id uuid NOT NULL,
                    delta integer NOT NULL CHECK (delta <> 0),
                    dispatched boolean,
                    PRIMARY KEY (organization_id, event_id)
                )
            """)
            )
            await connection.execute(
                text("""
                CREATE TABLE IF NOT EXISTS received (
                    organization_id uuid NOT NULL,
                    event_id uuid NOT NULL,
                    delta integer NOT NULL,
                    PRIMARY KEY (organization_id, event_id)
                )
            """)
            )
            await connection.execute(text("TRUNCATE ledger, received"))
        async with engine.connect() as observer:
            yield Database(async_sessionmaker(engine), observer)
    finally:
        await engine.dispose()

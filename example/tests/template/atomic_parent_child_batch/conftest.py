from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from dataclasses import dataclass, field
from typing import Protocol, cast

import pytest
from fast_ddd_adapter.session import SessionProvider, session_provider_scope
from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncConnection,
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool
from testcontainers.community.postgres import PostgresContainer
from testcontainers.core.container import DockerContainer
from testcontainers.core.wait_strategies import LogMessageWaitStrategy

from .command import Marker, Notify, create_parent_batch, mark_redis_attempt

type BatchRow = tuple[str, int, int, int | None]
type CommitProbe = Callable[[AsyncSession], Awaitable[None]]


class _RedisCommands(Protocol):
    async def execute_command(self, command: str) -> object: ...


_SELECT_ROWS = text("""
    SELECT 'parent', id, organization_id, request_key FROM recipe_batch_parent
    UNION ALL
    SELECT 'child', parent_id, item_id, NULL FROM recipe_batch_child
    UNION ALL
    SELECT 'result', parent_id, item_id, NULL FROM recipe_batch_result
    ORDER BY 1, 2, 3, 4
""")

_SCHEMA = (
    """
    CREATE TABLE recipe_batch_parent (
        id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        organization_id int NOT NULL,
        request_key int NOT NULL,
        item_ids int[] NOT NULL,
        UNIQUE (organization_id, request_key)
    )
    """,
    """
    CREATE TABLE recipe_batch_child (
        parent_id bigint REFERENCES recipe_batch_parent (id),
        item_id int,
        PRIMARY KEY (parent_id, item_id)
    )
    """,
    "CREATE TABLE recipe_batch_allowed_item (id int PRIMARY KEY)",
    "INSERT INTO recipe_batch_allowed_item SELECT generate_series(1, 100)",
    """
    CREATE TABLE recipe_batch_result (
        parent_id bigint,
        item_id int REFERENCES recipe_batch_allowed_item (id) DEFERRABLE INITIALLY DEFERRED,
        PRIMARY KEY (parent_id, item_id),
        FOREIGN KEY (parent_id, item_id) REFERENCES recipe_batch_child (parent_id, item_id)
    )
    """,
)


async def read_rows(executor: AsyncConnection | AsyncSession) -> tuple[BatchRow, ...]:
    return tuple(cast(BatchRow, tuple(row)) for row in await executor.execute(_SELECT_ROWS))


@dataclass(frozen=True)
class Notification:
    parent_id: int
    provider_active: bool
    rows: tuple[BatchRow, ...]


@dataclass
class Exercise:
    writer: AsyncEngine
    observer: AsyncEngine
    redis: Redis
    marker_calls: list[str] = field(default_factory=list[str])
    notification_calls: list[int] = field(default_factory=list[int])
    notifications: list[Notification] = field(default_factory=list[Notification])

    async def visible_rows(self) -> tuple[BatchRow, ...]:
        async with self.observer.connect() as connection:
            return await read_rows(connection)

    async def mark(self, key: str) -> None:
        self.marker_calls.append(key)
        await mark_redis_attempt(self.redis, key)

    async def create(
        self,
        item_ids: tuple[int, ...],
        *,
        organization_id: int = 7,
        request_key: int = 42,
        marker: Marker | None = None,
        before_commit: CommitProbe | None = None,
        notify: Notify | None = None,
    ) -> int:
        class ObservedSession(AsyncSession):
            async def commit(self) -> None:
                if before_commit is not None:
                    await before_commit(self)
                await super().commit()

        provider = SessionProvider(
            async_sessionmaker[AsyncSession](self.writer, class_=ObservedSession)
        )

        async def notify_after_commit(parent_id: int) -> None:
            self.notification_calls.append(parent_id)
            self.notifications.append(
                Notification(parent_id, provider.is_active, await self.visible_rows())
            )
            if notify is not None:
                await notify(parent_id)

        with session_provider_scope(provider):
            return await create_parent_batch(
                organization_id,
                request_key,
                item_ids,
                mark_attempt=marker if marker is not None else self.mark,
                notify=notify_after_commit,
            )


@pytest.fixture(scope="session")
def services() -> Iterator[tuple[str, str, int]]:
    with (
        PostgresContainer("postgres:18", driver="asyncpg") as postgres,
        DockerContainer("redis:7.2")
        .with_exposed_ports(6379)
        .waiting_for(LogMessageWaitStrategy("Ready to accept connections")) as redis,
    ):
        yield (
            postgres.get_connection_url(),
            redis.get_container_host_ip(),
            int(redis.get_exposed_port(6379)),
        )


@pytest.fixture
async def exercise(services: tuple[str, str, int]) -> AsyncIterator[Exercise]:
    url, host, port = services
    writer = create_async_engine(
        url,
        isolation_level="READ COMMITTED",
        connect_args={"server_settings": {"search_path": "recipe_batch", "lock_timeout": "10s"}},
        pool_size=2,
        max_overflow=0,
        pool_timeout=5,
    )
    observer = create_async_engine(
        url,
        isolation_level="READ COMMITTED",
        connect_args={"server_settings": {"search_path": "recipe_batch"}},
        poolclass=NullPool,
    )
    try:
        async with writer.begin() as connection:
            await connection.execute(text("DROP SCHEMA IF EXISTS recipe_batch CASCADE"))
            await connection.execute(text("CREATE SCHEMA recipe_batch"))
            for statement in _SCHEMA:
                await connection.execute(text(statement))
        async with Redis(
            host=host,
            port=port,
            socket_connect_timeout=2,
            socket_timeout=2,
            retry=Retry(NoBackoff(), 0),
        ) as client:
            await cast(_RedisCommands, client).execute_command("FLUSHDB")
            yield Exercise(writer, observer, client)
    finally:
        await observer.dispose()
        await writer.dispose()

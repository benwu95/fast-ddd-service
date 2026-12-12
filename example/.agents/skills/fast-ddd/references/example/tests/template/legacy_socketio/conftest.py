import asyncio
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from typing import Protocol, cast
from uuid import uuid4

import pytest
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool
from testcontainers.community.postgres import PostgresContainer
from testcontainers.core.container import DockerContainer
from testcontainers.core.wait_strategies import LogMessageWaitStrategy


class _Commands(Protocol):
    async def execute_command(self, *args: str) -> object: ...


@dataclass(frozen=True)
class RedisCase:
    url: str
    producer_url: str
    channel: str
    user: str
    redis: Redis

    async def allow_publish(self, *, allowed: bool) -> None:
        command = "+publish" if allowed else "-publish"
        await cast(_Commands, self.redis).execute_command("ACL", "SETUSER", self.user, command)

    async def subscribers(self) -> int:
        [(channel, count)] = cast(
            list[tuple[bytes, int]],
            await cast(_Commands, self.redis).execute_command("PUBSUB NUMSUB", self.channel),
        )
        assert channel == self.channel.encode()
        return count

    async def wait_for_subscribers(self, expected: int) -> None:
        async with asyncio.timeout(4):
            while await self.subscribers() != expected:  # noqa: ASYNC110 - remote Redis state
                await asyncio.sleep(0.02)

    async def check_closed(self) -> None:
        async with asyncio.timeout(4):
            subscribers = await self.subscribers()
            producers = await self.producer_connections()
            print(f"at shutdown: subscribers={subscribers}, producer connections={producers}")
            while await self.subscribers() or await self.producer_connections():  # noqa: ASYNC110
                await asyncio.sleep(0.02)

    async def publish_counts(self) -> tuple[int, int]:
        counts = cast(
            dict[str, dict[str, int]],
            await cast(_Commands, self.redis).execute_command("INFO", "commandstats"),
        )
        publish = counts.get("cmdstat_publish", {})
        return publish.get("calls", 0), publish.get("rejected_calls", 0)

    async def producer_connections(self) -> int:
        clients = cast(
            list[dict[str, str]], await cast(_Commands, self.redis).execute_command("CLIENT LIST")
        )
        return sum(client["user"] == self.user for client in clients)


@pytest.fixture(scope="session")
def _redis_container() -> Iterator[DockerContainer]:
    with (
        DockerContainer("redis:7.2")
        .with_exposed_ports(6379)
        .waiting_for(LogMessageWaitStrategy("Ready to accept connections")) as container
    ):
        yield container


@pytest.fixture
async def redis_case(_redis_container: DockerContainer) -> AsyncIterator[RedisCase]:
    host = _redis_container.get_container_host_ip()
    port = int(_redis_container.get_exposed_port(6379))
    channel = f"legacy-{uuid4().hex}"
    user = channel
    password = uuid4().hex
    async with Redis(host=host, port=port) as redis:
        commands = cast(_Commands, redis)
        await commands.execute_command(
            "ACL",
            "SETUSER",
            user,
            "on",
            f">{password}",
            f"&{channel}",
            "+@connection",
            "+subscribe",
            "+unsubscribe",
            "+publish",
        )
        try:
            yield RedisCase(
                f"redis://{host}:{port}",
                f"redis://{user}:{password}@{host}:{port}",
                channel,
                user,
                redis,
            )
        finally:
            await commands.execute_command("ACL", "DELUSER", user)


@dataclass(frozen=True)
class Database:
    writer: AsyncEngine
    observer: AsyncEngine

    async def read(self, update_id: str) -> str | None:
        async with self.observer.connect() as connection:
            result = await connection.execute(
                text("SELECT note FROM legacy_update WHERE update_id = :update_id"),
                {"update_id": update_id},
            )
            return cast(str | None, result.scalar_one_or_none())


@pytest.fixture(scope="session")
def _postgres_container() -> Iterator[PostgresContainer]:
    with PostgresContainer("postgres:18", driver="asyncpg") as container:
        yield container


@pytest.fixture(scope="session")
async def database(_postgres_container: PostgresContainer) -> AsyncIterator[Database]:
    url = _postgres_container.get_connection_url()
    writer = create_async_engine(url, pool_size=1, max_overflow=0)
    observer = create_async_engine(url, poolclass=NullPool)
    try:
        async with writer.begin() as connection:
            await connection.execute(
                text("""
                CREATE TABLE legacy_update (
                    update_id text PRIMARY KEY,
                    tenant_id text NOT NULL,
                    room_id text NOT NULL,
                    note text NOT NULL
                )
            """)
            )
        yield Database(writer, observer)
    finally:
        try:
            await observer.dispose()
        finally:
            await writer.dispose()

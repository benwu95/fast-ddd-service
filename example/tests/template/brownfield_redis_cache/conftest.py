from collections.abc import AsyncGenerator, AsyncIterator, Iterator
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from typing import Protocol, cast

import pytest
from fast_ddd_adapter.testing import count_statements
from httpx2 import ASGITransport, AsyncClient
from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from testcontainers.community.postgres import PostgresContainer
from testcontainers.core.container import DockerContainer
from testcontainers.core.wait_strategies import LogMessageWaitStrategy

from .cache import AdoptedCache, LegacyCache
from .http import make_app
from .reports import ReportController, ReportRepository


@dataclass(frozen=True, slots=True)
class CacheExercise:
    engine: AsyncEngine
    redis: Redis
    legacy: AsyncClient
    adopted: AsyncClient
    legacy_cache: LegacyCache
    adopted_cache: AdoptedCache

    @asynccontextmanager
    async def observe(
        self,
        label: str,
        *,
        commands: dict[str, int],
        scope: int = 0,
        origin: int = 0,
        writes: int = 0,
    ) -> AsyncGenerator[None]:
        before = await _command_counts(self.redis)
        with count_statements(self.engine) as sql:
            yield
        after = await _command_counts(self.redis)
        redis_calls = {
            name: count - before.get(name, 0)
            for name, count in after.items()
            if name != "info" and count != before.get(name, 0)
        }
        scopes = sum("FROM report_grants" in statement for statement in sql.statements)
        reads = sum(
            statement.startswith("SELECT payload FROM reports") for statement in sql.statements
        )
        updates = sum(statement.startswith("UPDATE reports") for statement in sql.statements)
        print(f"{label}: Redis={redis_calls}, SQL(scope/origin/write)={scopes}/{reads}/{updates}")
        assert (redis_calls, scopes, reads, updates) == (commands, scope, origin, writes)
        assert sql.count == scopes + reads + updates, sql.statements


class _RedisCommands(Protocol):
    async def execute_command(self, *args: str | bytes | int) -> object: ...


async def redis_command(redis: Redis, *args: str | bytes | int) -> object:
    return await cast(_RedisCommands, redis).execute_command(*args)


async def _command_counts(redis: Redis) -> dict[str, int]:
    stats = cast(dict[str, dict[str, int]], await redis_command(redis, "INFO", "commandstats"))
    return {
        name.removeprefix("cmdstat_"): counters["calls"] + counters["rejected_calls"]
        for name, counters in stats.items()
    }


@pytest.fixture(scope="session")
def _redis_container() -> Iterator[DockerContainer]:
    with (
        DockerContainer("redis:7.2")
        .with_exposed_ports(6379)
        .waiting_for(LogMessageWaitStrategy("Ready to accept connections")) as container
    ):
        yield container


@pytest.fixture(scope="session")
def _postgres_container() -> Iterator[PostgresContainer]:
    with PostgresContainer("postgres:18", driver="asyncpg") as container:
        yield container


@pytest.fixture(scope="session")
async def _cache_database(_postgres_container: PostgresContainer) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(_postgres_container.get_connection_url())
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "CREATE TABLE reports (tenant text, report_id text, payload text NOT NULL,"
                    " PRIMARY KEY (tenant, report_id))"
                )
            )
            await connection.execute(
                text(
                    "CREATE TABLE report_grants (tenant text, report_id text, subject text,"
                    " PRIMARY KEY (tenant, report_id, subject))"
                )
            )
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture
async def exercise(
    _cache_database: AsyncEngine, _redis_container: DockerContainer
) -> AsyncIterator[CacheExercise]:
    async with _cache_database.begin() as connection:
        await connection.execute(text("TRUNCATE reports, report_grants"))
        await connection.execute(
            text(
                "INSERT INTO reports VALUES ('alpha', 'summary', 'null'),"
                " ('alpha', 'restricted', '42'), ('beta', 'summary', '99')"
            )
        )
        await connection.execute(
            text("INSERT INTO report_grants VALUES ('alpha', 'restricted', 'alpha-reader')")
        )

    host = _redis_container.get_container_host_ip()
    port = int(_redis_container.get_exposed_port(6379))
    async with AsyncExitStack() as stack:
        redis = await stack.enter_async_context(Redis(host=host, port=port))
        await redis_command(redis, "FLUSHDB")
        versions: list[Redis] = []
        for name in ("legacy", "adopted"):
            client = Redis(
                host=host,
                port=port,
                socket_timeout=1,
                socket_connect_timeout=1,
                retry=Retry(NoBackoff(), 0),
                client_name=name,
            )
            versions.append(await stack.enter_async_context(client))
            await redis_command(client, "PING")
        legacy_cache = LegacyCache(versions[0])
        adopted_cache = AdoptedCache(versions[1])
        repository = ReportRepository(_cache_database)
        legacy = await stack.enter_async_context(
            AsyncClient(
                transport=ASGITransport(app=make_app(ReportController(repository, legacy_cache))),
                base_url="http://test",
            )
        )
        adopted = await stack.enter_async_context(
            AsyncClient(
                transport=ASGITransport(app=make_app(ReportController(repository, adopted_cache))),
                base_url="http://test",
            )
        )
        yield CacheExercise(_cache_database, redis, legacy, adopted, legacy_cache, adopted_cache)

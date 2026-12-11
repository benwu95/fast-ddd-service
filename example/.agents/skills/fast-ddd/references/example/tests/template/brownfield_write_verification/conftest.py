import asyncio
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from testcontainers.community.postgres import PostgresContainer

LEGACY_REVISION = "legacy_write_0001"


def legacy_config(migrations: Path, url: str) -> Config:
    config = Config()
    for option, value in (("script_location", str(migrations)), ("sqlalchemy.url", url)):
        config.set_main_option(option, value.replace("%", "%%"))
    return config


@pytest.fixture(scope="session")
def write_postgres() -> Iterator[PostgresContainer]:
    with PostgresContainer("postgres:18", driver="asyncpg") as container:
        yield container


@pytest.fixture(scope="session")
async def _migrated_database(write_postgres: PostgresContainer) -> AsyncIterator[AsyncEngine]:
    url = write_postgres.get_connection_url()
    config = legacy_config(Path(__file__).with_name("migrations"), url)
    await asyncio.to_thread(command.upgrade, config, LEGACY_REVISION)

    engine = create_async_engine(
        url,
        isolation_level="READ COMMITTED",
        pool_size=4,
        max_overflow=0,
        pool_timeout=5,
        connect_args={"server_settings": {"lock_timeout": "10s", "statement_timeout": "12s"}},
    )
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture
async def write_database(_migrated_database: AsyncEngine) -> AsyncIterator[AsyncEngine]:
    try:
        yield _migrated_database
    finally:
        async with _migrated_database.begin() as connection:
            await connection.execute(text("TRUNCATE legacy_write.inventory, legacy_write.ledger"))

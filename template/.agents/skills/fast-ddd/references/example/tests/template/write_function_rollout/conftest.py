import asyncio
from collections.abc import AsyncIterator, Iterator
from contextlib import AsyncExitStack
from dataclasses import dataclass
from pathlib import Path
from secrets import token_hex
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from testcontainers.community.postgres import PostgresContainer

FLOOR = "write_rollout_0001"
INSTALLED = "write_rollout_0002"
MIGRATOR = "rollout_migrator"
LEGACY = "rollout_legacy"
RUNTIME = "rollout_runtime"


@dataclass(frozen=True)
class RolloutDatabase:
    migrator: AsyncEngine
    legacy: AsyncEngine
    runtime: AsyncEngine

    def alembic_config(self) -> Config:
        config = Config()
        for option, value in (
            ("script_location", str(Path(__file__).with_name("migrations"))),
            ("sqlalchemy.url", self.migrator.url.render_as_string(hide_password=False)),
        ):
            config.set_main_option(option, value.replace("%", "%%"))
        return config


@pytest.fixture(scope="session")
def _postgres() -> Iterator[PostgresContainer]:
    with PostgresContainer("postgres:18", driver="asyncpg") as container:
        yield container


@pytest.fixture(scope="session")
async def _role_urls(_postgres: PostgresContainer) -> AsyncIterator[tuple[URL, dict[str, URL]]]:
    admin_url = make_url(_postgres.get_connection_url())
    roles = {
        role: admin_url.set(username=role, password=token_hex(16))
        for role in (MIGRATOR, LEGACY, RUNTIME)
    }
    engine = create_async_engine(admin_url)
    try:
        async with engine.begin() as connection:
            for role, url in roles.items():
                # The identifiers are constants and the fixture passwords are hex strings.
                await connection.execute(
                    text(f"CREATE ROLE {role} LOGIN PASSWORD '{url.password}'")
                )
        yield admin_url, roles
    finally:
        await engine.dispose()


@pytest.fixture
async def legacy_database(_role_urls: tuple[URL, dict[str, URL]]) -> AsyncIterator[RolloutDatabase]:
    admin_url, roles = _role_urls
    name = f"rollout_{uuid4().hex}"
    async with AsyncExitStack() as stack:
        admin = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
        stack.push_async_callback(admin.dispose)
        async with admin.connect() as connection:
            await connection.execute(text(f"CREATE DATABASE {name} OWNER {MIGRATOR}"))

        async def drop_database() -> None:
            async with admin.connect() as connection:
                await connection.execute(text(f"DROP DATABASE {name}"))

        stack.push_async_callback(drop_database)
        engines: list[AsyncEngine] = []
        for role in (MIGRATOR, LEGACY, RUNTIME):
            engine = create_async_engine(
                roles[role].set(database=name),
                isolation_level="READ COMMITTED",
                pool_timeout=5,
                connect_args={
                    "server_settings": {"lock_timeout": "10s", "statement_timeout": "12s"}
                },
            )
            stack.push_async_callback(engine.dispose)
            engines.append(engine)

        database = RolloutDatabase(*engines)
        async with database.migrator.begin() as connection:
            await connection.execute(text("CREATE SCHEMA write_rollout"))
        await asyncio.to_thread(command.upgrade, database.alembic_config(), FLOOR)
        yield database


@pytest.fixture
async def rollout_database(legacy_database: RolloutDatabase) -> RolloutDatabase:
    await asyncio.to_thread(command.upgrade, legacy_database.alembic_config(), INSTALLED)
    return legacy_database

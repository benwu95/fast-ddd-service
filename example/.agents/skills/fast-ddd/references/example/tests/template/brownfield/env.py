"""Alembic environment of the legacy system the brownfield recipe takes over.

The schema and seed paths share this file but keep separate version tables in separate
PostgreSQL schemas, as the legacy system did; each path's Config sets ``sqlalchemy.url``,
``version_table``, ``version_table_schema`` and ``version_locations``. Alembic creates the
version table before the first revision runs, so its schema is created here.
"""

import asyncio

from alembic import context
from sqlalchemy import Connection, text
from sqlalchemy.ext.asyncio import create_async_engine

config = context.config


def run_migrations(connection: Connection) -> None:
    schema = config.get_main_option("version_table_schema", "")
    connection.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{schema}"'))
    context.configure(
        connection=connection,
        version_table=config.get_main_option("version_table"),
        version_table_schema=schema,
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_online() -> None:
    engine = create_async_engine(config.get_main_option("sqlalchemy.url", ""))
    async with engine.connect() as connection:
        await connection.run_sync(run_migrations)
        await connection.commit()
    await engine.dispose()


asyncio.run(run_online())

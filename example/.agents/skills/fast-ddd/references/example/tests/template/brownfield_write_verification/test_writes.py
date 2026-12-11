from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import CompileError, DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from .conftest import LEGACY_REVISION, legacy_config
from .diagnostics import capture_cursor
from .support import db_clock, driver_error, insert_item, read_item
from .writers import Writer, core_update, write_item


@pytest.mark.parametrize(
    ("migrations_dir", "password"), [("legacy 100%", "example"), ("legacy", "example%25password")]
)
def test_alembic_preserves_literal_percent(
    tmp_path: Path, migrations_dir: str, password: str
) -> None:
    directory = tmp_path / migrations_dir
    url = f"postgresql+asyncpg://example:{password}@localhost/inventory"
    config = legacy_config(directory, url)
    assert config.get_main_option("script_location") == str(directory)
    assert config.get_main_option("sqlalchemy.url") == url


@pytest.mark.parametrize("writer", ["v1", "v2"])
async def test_insert_trigger_and_cold_update(write_database: AsyncEngine, writer: Writer) -> None:
    async with write_database.connect() as observer, write_database.begin() as connection:
        assert await observer.scalar(text("SELECT version_num FROM legacy_write_revision")) == (
            LEGACY_REVISION
        )
        assert await observer.scalar(text("SHOW transaction_isolation")) == "read committed"
        transaction_start = await connection.scalar(text("SELECT transaction_timestamp()"))
        assert isinstance(transaction_start, datetime)
        start = await db_clock(observer)
        assert transaction_start < start
        with capture_cursor(connection) as inserts:
            created = await insert_item(connection, quantity=-7)
        assert created.quantity == 0
        assert start <= created.updated_at <= await db_clock(observer)
        assert inserts[0].parameters == (1, 1, 101, -7)
        assert await read_item(observer) is None

    async with write_database.connect() as observer, write_database.begin() as connection:
        assert await read_item(observer) == created
        transaction_start = await connection.scalar(text("SELECT transaction_timestamp()"))
        assert isinstance(transaction_start, datetime)
        start = await db_clock(observer)
        assert transaction_start < start
        with capture_cursor(connection) as updates:
            updated = await write_item(connection, writer, tenant=1, item=1, owner=101, quantity=-7)
        assert updated is not None
        assert updated.quantity == -7
        assert start <= updated.updated_at <= await db_clock(observer)
        assert await read_item(observer) == created

        (call,) = updates
        assert call.end is not None
        assert call.parameters == (-7, 1, 1, 101)
        assert tuple(type(value) for value in call.parameters) == (int, int, int, int)
        assert call.sql.lstrip().startswith("UPDATE legacy_write.inventory")
        assert "$1::INTEGER" in call.sql
        assert "$4::INTEGER" in call.sql
        plan = await connection.exec_driver_sql(f"EXPLAIN {call.sql}", call.parameters)
        assert any("Update on inventory" in str(line[0]) for line in plan.all())
        assert await read_item(connection) == updated

    async with write_database.connect() as observer:
        assert await read_item(observer) == updated


async def test_where_bind_collision(write_database: AsyncEngine) -> None:
    async with write_database.begin() as connection:
        original = await insert_item(connection, quantity=14)
        with (
            capture_cursor(connection) as calls,
            pytest.raises(CompileError, match="name 'item_id' is reserved"),
        ):
            await connection.execute(
                core_update(item_bind="item_id"),
                {"item_id": 1, "where_tenant": 1, "where_owner": 101, "set_quantity": 17},
            )
        assert calls == []
        assert await read_item(connection) == original
        updated = await write_item(connection, "v1", tenant=1, item=1, owner=101, quantity=17)
        assert updated is not None
        assert updated.quantity == 17
    async with write_database.connect() as observer:
        assert await read_item(observer) == updated


async def test_wrong_legacy_column_rolls_back_outer_write(write_database: AsyncEngine) -> None:
    async with write_database.begin() as connection:
        original = await insert_item(connection, quantity=8)
        assert (
            await connection.scalar(text("SELECT writer FROM legacy_write.ledger LIMIT 1")) is None
        )

    async with write_database.connect() as connection:
        transaction = await connection.begin()
        updated = await write_item(connection, "v2", tenant=1, item=1, owner=101, quantity=12)
        assert updated is not None
        assert updated.quantity == 12
        with pytest.raises(DBAPIError) as failure:
            await connection.execute(
                text("SELECT writer FROM legacy_write.inventory WHERE item_id = :item"), {"item": 1}
            )
        await transaction.rollback()

    native = driver_error(failure.value)
    assert getattr(native, "sqlstate", None) == "42703"
    assert 'column "writer" does not exist' in str(native)
    async with write_database.connect() as observer:
        assert await read_item(observer) == original


@pytest.mark.parametrize("quantity", [-(2**31), 2**31 - 1])
async def test_integer_endpoints_round_trip(write_database: AsyncEngine, quantity: int) -> None:
    async with write_database.begin() as connection:
        await insert_item(connection, quantity=0)
        assert (
            await connection.scalar(
                text("SELECT pg_typeof(quantity)::text FROM legacy_write.inventory")
            )
            == "integer"
        )
        updated = await write_item(connection, "v1", tenant=1, item=1, owner=101, quantity=quantity)
        assert updated is not None
        assert updated.quantity == quantity
    async with write_database.connect() as observer:
        assert await read_item(observer) == updated


@pytest.mark.parametrize("quantity", [-(2**31) - 1, 2**31])
async def test_integer_overflow_rolls_back_savepoint(
    write_database: AsyncEngine, quantity: int
) -> None:
    async with write_database.begin() as connection:
        original = await insert_item(connection, quantity=5)
        savepoint = await connection.begin_nested()
        await write_item(connection, "v2", tenant=1, item=1, owner=101, quantity=6)
        with capture_cursor(connection) as attempts, pytest.raises(DBAPIError) as failed:
            await write_item(connection, "v2", tenant=1, item=1, owner=101, quantity=quantity)
        await savepoint.rollback()
        (attempt,) = attempts
        assert attempt.parameters == (quantity, 1, 1, 101)
        assert attempt.end is None
        assert "out of int32 range" in str(driver_error(failed.value))
        assert await read_item(connection) == original
    async with write_database.connect() as observer:
        assert await read_item(observer) == original


@pytest.mark.parametrize("writer", ["v1", "v2"])
async def test_mutation_scope_is_current(write_database: AsyncEngine, writer: Writer) -> None:
    async with write_database.begin() as connection:
        original = await insert_item(connection, quantity=10)
        other_tenant = await insert_item(connection, tenant=2, quantity=30)
        assert (
            await write_item(connection, writer, tenant=3, item=1, owner=101, quantity=80) is None
        )
        assert (
            await write_item(connection, writer, tenant=1, item=1, owner=102, quantity=80) is None
        )
        assert await read_item(connection) == original

    async with write_database.begin() as connection:
        result = await connection.execute(
            text(
                "UPDATE legacy_write.inventory SET writable = false "
                "WHERE tenant_id = :tenant AND item_id = :item"
            ),
            {"tenant": 1, "item": 1},
        )
        assert result.rowcount == 1
    async with write_database.begin() as connection:
        assert (
            await write_item(connection, writer, tenant=1, item=1, owner=101, quantity=80) is None
        )
    async with write_database.connect() as observer:
        revoked = await read_item(observer)
        assert revoked is not None
        assert not revoked.writable
        assert revoked.quantity == original.quantity
        assert revoked.updated_at == original.updated_at
        assert await read_item(observer, tenant=2) == other_tenant

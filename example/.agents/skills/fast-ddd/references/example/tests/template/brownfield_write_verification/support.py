from datetime import datetime
from typing import cast

from sqlalchemy import Integer, bindparam, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection

from .writers import ItemSnapshot

_INSERT = text("""
    INSERT INTO legacy_write.inventory (tenant_id, item_id, owner_id, quantity)
    VALUES (:tenant, :item, :owner, :quantity)
    RETURNING quantity, writable, updated_at
    """).bindparams(
    *(bindparam(key, type_=Integer) for key in ("tenant", "item", "owner", "quantity"))
)


async def insert_item(
    connection: AsyncConnection, *, tenant: int = 1, item: int = 1, owner: int = 101, quantity: int
) -> ItemSnapshot:
    result = await connection.execute(
        _INSERT, {"tenant": tenant, "item": item, "owner": owner, "quantity": quantity}
    )
    assert result.rowcount == 1
    row = result.one()
    return ItemSnapshot(
        cast(int, row.quantity), cast(bool, row.writable), cast(datetime, row.updated_at)
    )


async def read_item(
    connection: AsyncConnection, *, tenant: int = 1, item: int = 1
) -> ItemSnapshot | None:
    result = await connection.execute(
        text("""
            SELECT quantity, writable, updated_at FROM legacy_write.inventory
            WHERE tenant_id = :tenant AND item_id = :item
            """),
        {"tenant": tenant, "item": item},
    )
    row = result.one_or_none()
    if row is None:
        return None
    return ItemSnapshot(
        cast(int, row.quantity), cast(bool, row.writable), cast(datetime, row.updated_at)
    )


async def db_clock(connection: AsyncConnection) -> datetime:
    value = await connection.scalar(text("SELECT clock_timestamp()"))
    assert isinstance(value, datetime)
    return value


def driver_error(error: DBAPIError) -> BaseException:
    assert error.orig is not None
    cause = error.orig.__cause__
    assert cause is not None
    return cause

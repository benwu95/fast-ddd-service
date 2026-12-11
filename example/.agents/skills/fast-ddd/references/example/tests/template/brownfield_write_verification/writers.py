from dataclasses import dataclass
from datetime import datetime
from typing import Literal, cast

from sqlalchemy import (
    Boolean,
    DateTime,
    Integer,
    String,
    Update,
    bindparam,
    column,
    func,
    table,
    text,
    update,
)
from sqlalchemy.ext.asyncio import AsyncConnection
from sqlalchemy.sql import Executable

Writer = Literal["v1", "v2"]
_Result = Literal["written", "denied", "duplicate"]
_TENANT = column("tenant_id", Integer)
_ITEM = column("item_id", Integer)
_OWNER = column("owner_id", Integer)
_WRITABLE = column("writable", Boolean)
_QUANTITY = column("quantity", Integer)
_UPDATED = column("updated_at", DateTime(timezone=True))
_INVENTORY = table(
    "inventory", _TENANT, _ITEM, _OWNER, _WRITABLE, _QUANTITY, _UPDATED, schema="legacy_write"
)


@dataclass(frozen=True)
class ItemSnapshot:
    quantity: int
    writable: bool
    updated_at: datetime


def core_update(item_bind: str = "where_item_id") -> Update:
    return (
        update(_INVENTORY)
        .where(
            bindparam("where_tenant", type_=Integer) == _TENANT,
            bindparam(item_bind, type_=Integer) == _ITEM,
            bindparam("where_owner", type_=Integer) == _OWNER,
            _WRITABLE.is_(True),
        )
        .values(
            quantity=bindparam("set_quantity", type_=Integer), updated_at=func.clock_timestamp()
        )
        .returning(_QUANTITY, _WRITABLE, _UPDATED)
    )


_TEXT_UPDATE = text("""
    UPDATE legacy_write.inventory
    SET quantity = :set_quantity, updated_at = clock_timestamp()
    WHERE tenant_id = :where_tenant AND item_id = :where_item_id
        AND owner_id = :where_owner AND writable IS TRUE
    RETURNING quantity, writable, updated_at
    """).bindparams(
    bindparam("set_quantity", type_=Integer),
    bindparam("where_tenant", type_=Integer),
    bindparam("where_item_id", type_=Integer),
    bindparam("where_owner", type_=Integer),
)
_WRITES: dict[Writer, Executable] = {"v1": core_update(), "v2": _TEXT_UPDATE}


async def write_item(
    connection: AsyncConnection,
    writer: Writer,
    *,
    tenant: int,
    item: int,
    owner: int,
    quantity: int,
) -> ItemSnapshot | None:
    result = await connection.execute(
        _WRITES[writer],
        {
            "where_tenant": tenant,
            "where_item_id": item,
            "where_owner": owner,
            "set_quantity": quantity,
        },
    )
    row = result.one_or_none()
    assert result.rowcount == int(row is not None)
    if row is None:
        return None
    return ItemSnapshot(
        cast(int, row.quantity), cast(bool, row.writable), cast(datetime, row.updated_at)
    )


_LEDGER_INSERT = """
    INSERT INTO legacy_write.ledger (tenant_id, request_id, item_id, writer)
    VALUES (:tenant, :request, :item, :writer)
    """
_CLAIM = text(
    _LEDGER_INSERT
    + """
    ON CONFLICT ON CONSTRAINT ledger_tenant_request_key DO NOTHING
    RETURNING request_id
    """
).bindparams(
    bindparam("tenant", type_=Integer),
    bindparam("request", type_=String),
    bindparam("item", type_=Integer),
    bindparam("writer", type_=String),
)


async def write_request(
    connection: AsyncConnection,
    writer: Writer,
    *,
    request: str,
    tenant: int,
    item: int,
    owner: int,
    quantity: int,
) -> _Result:
    if not connection.in_transaction():
        raise RuntimeError("write_request requires an outer transaction")
    async with connection.begin_nested() as savepoint:
        claimed = await connection.scalar(
            _CLAIM, {"tenant": tenant, "request": request, "item": item, "writer": writer}
        )
        if claimed is None:
            return "duplicate"
        updated = await write_item(
            connection, writer, tenant=tenant, item=item, owner=owner, quantity=quantity
        )
        if updated is None:
            await savepoint.rollback()
            return "denied"
        return "written"

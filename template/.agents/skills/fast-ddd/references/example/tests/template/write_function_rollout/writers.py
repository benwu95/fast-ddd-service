from dataclasses import dataclass
from typing import Literal, cast

from sqlalchemy import BigInteger, Integer, bindparam, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

WritePath = Literal["legacy", "function"]
_BINDS = (
    bindparam("tenant_id", type_=Integer),
    bindparam("item_id", type_=Integer),
    bindparam("delta", type_=BigInteger),
)
_UPDATE = text("""
    UPDATE write_rollout.stock
    SET quantity = quantity + :delta
    WHERE tenant_id = :tenant_id AND item_id = :item_id
    RETURNING quantity, revision
    """).bindparams(*_BINDS)
_MARKER = text("""
    SELECT epoch FROM write_rollout.marker WHERE tenant_id = :tenant_id
    """).bindparams(_BINDS[0])
_FUNCTION = text("""
    SELECT quantity, revision, marker
    FROM write_rollout.adjust_stock(:tenant_id, :item_id, :delta)
    """).bindparams(*_BINDS)


@dataclass(frozen=True)
class Adjustment:
    quantity: int
    revision: int
    marker: int


async def adjust_stock(
    executor: AsyncConnection | AsyncSession,
    path: WritePath,
    *,
    tenant_id: int,
    item_id: int,
    delta: int,
) -> Adjustment | None:
    params = {"tenant_id": tenant_id, "item_id": item_id, "delta": delta}
    if path == "function":
        row = (await executor.execute(_FUNCTION, params)).one_or_none()
        return Adjustment(*cast(tuple[int, int, int], tuple(row))) if row is not None else None

    updated = (await executor.execute(_UPDATE, params)).one_or_none()
    if updated is None:
        return None
    marker = (await executor.execute(_MARKER, {"tenant_id": tenant_id})).scalar_one()
    return Adjustment(*cast(tuple[int, int], tuple(updated)), cast(int, marker))

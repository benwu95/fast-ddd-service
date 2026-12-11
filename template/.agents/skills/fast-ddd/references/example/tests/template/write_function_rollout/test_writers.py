from time import perf_counter
from typing import cast

import pytest
from fast_ddd_adapter.controller import execute
from fast_ddd_adapter.session import SessionProvider, session_provider_scope
from sqlalchemy import event, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker
from sqlalchemy.sql import TextClause

from .conftest import RolloutDatabase
from .writers import Adjustment, WritePath, adjust_stock


@pytest.mark.parametrize("path", ["legacy", "function"])
async def test_driver_call(rollout_database: RolloutDatabase, path: WritePath) -> None:
    calls: list[tuple[str, tuple[object, ...]]] = []

    def before(
        _conn: object, _cursor: object, sql: str, parameters: object, _ctx: object, many: bool
    ) -> None:
        assert not many
        assert isinstance(parameters, tuple)
        calls.append((" ".join(sql.split()), cast(tuple[object, ...], parameters)))

    delta = 2**31 + 1
    engine = rollout_database.legacy if path == "legacy" else rollout_database.runtime
    async with engine.connect() as connection:
        tx = await connection.begin()
        event.listen(connection.sync_connection, "before_cursor_execute", before)
        started = perf_counter()
        try:
            result = await adjust_stock(connection, path, tenant_id=1, item_id=1, delta=delta)
        finally:
            returned = perf_counter()
            event.remove(connection.sync_connection, "before_cursor_execute", before)
        commit_started = perf_counter()
        await tx.commit()
        committed = perf_counter()

    assert result == Adjustment(10 + delta, 1, 100)
    if path == "legacy":
        (update, update_args), (select, select_args) = calls
        assert (
            "quantity + $1::BIGINT WHERE tenant_id = $2::INTEGER AND item_id = $3::INTEGER"
            in update
        )
        assert select == "SELECT epoch FROM write_rollout.marker WHERE tenant_id = $1::INTEGER"
        assert update_args == (delta, 1, 1)
        assert select_args == (1,)
    else:
        ((sql, args),) = calls
        assert sql == (
            "SELECT quantity, revision, marker "
            "FROM write_rollout.adjust_stock($1::INTEGER, $2::INTEGER, $3::BIGINT)"
        )
        assert args == (1, 1, delta)

    assert await _read_rows(rollout_database.migrator, _STOCK) == [
        (1, 1, 10 + delta, 1),
        (1, 2, 20, 0),
        (2, 1, 90, 0),
        (2, 3, 100, 0),
    ]

    print(
        f"path={path} client_sql={len(calls)} samples=1 "
        f"call_ms={(returned - started) * 1000:.3f} "
        f"call_through_commit_ms={(committed - started) * 1000:.3f} "
        f"hold_floor_ms={(commit_started - returned) * 1000:.3f} "
        f"hold_ceiling_ms={(committed - started) * 1000:.3f}"
    )


@pytest.mark.parametrize("path", ["legacy", "function"])
async def test_scope_and_commit(rollout_database: RolloutDatabase, path: WritePath) -> None:
    db = rollout_database
    engine = db.legacy if path == "legacy" else db.runtime
    provider = SessionProvider(async_sessionmaker(engine))

    async def operation() -> None:
        assert await adjust_stock(provider.session, path, tenant_id=1, item_id=3, delta=1) is None
        assert await adjust_stock(provider.session, path, tenant_id=1, item_id=999, delta=1) is None
        assert await adjust_stock(
            provider.session, path, tenant_id=1, item_id=1, delta=1
        ) == Adjustment(11, 1, 100)
        assert await adjust_stock(
            provider.session, path, tenant_id=2, item_id=1, delta=1
        ) == Adjustment(91, 1, 900)

    with session_provider_scope(provider):
        await execute(operation)

    assert await _read_rows(db.migrator, _STOCK) == [
        (1, 1, 11, 1),
        (1, 2, 20, 0),
        (2, 1, 91, 1),
        (2, 3, 100, 0),
    ]
    assert await _read_rows(db.migrator, _AUDIT) == [(1, 1, 11, 1), (2, 1, 91, 1)]


_STOCK = text("""
    SELECT tenant_id, item_id, quantity, revision FROM write_rollout.stock
    ORDER BY tenant_id, item_id
    """)
_AUDIT = text("""
    SELECT tenant_id, item_id, quantity, revision FROM write_rollout.audit
    ORDER BY tenant_id, item_id, revision
    """)


async def _read_rows(engine: AsyncEngine, statement: TextClause) -> list[tuple[int, int, int, int]]:
    async with engine.connect() as connection:
        rows = await connection.execute(statement)
        return [cast(tuple[int, int, int, int], tuple(row)) for row in rows]


@pytest.mark.parametrize("path", ["legacy", "function"])
async def test_check_rollback(rollout_database: RolloutDatabase, path: WritePath) -> None:
    db = rollout_database
    engine = db.legacy if path == "legacy" else db.runtime
    provider = SessionProvider(async_sessionmaker(engine))
    before = await _read_rows(db.migrator, _STOCK)
    with session_provider_scope(provider), pytest.raises(IntegrityError) as failure:
        await execute(
            lambda: adjust_stock(provider.session, path, tenant_id=1, item_id=1, delta=-11)
        )
    assert getattr(failure.value.orig, "sqlstate", None) == "23514"
    assert not provider.is_active
    assert await _read_rows(db.migrator, _STOCK) == before
    assert await _read_rows(db.migrator, _AUDIT) == []


@pytest.mark.parametrize("path", ["legacy", "function"])
async def test_deferred_constraint_rolls_back_entire_transaction(
    rollout_database: RolloutDatabase, path: WritePath
) -> None:
    db = rollout_database
    engine = db.legacy if path == "legacy" else db.runtime
    provider = SessionProvider(async_sessionmaker(engine))
    before = await _read_rows(db.migrator, _STOCK)
    handler_finished = False

    async def operation() -> None:
        nonlocal handler_finished
        assert await adjust_stock(
            provider.session, path, tenant_id=1, item_id=2, delta=1
        ) == Adjustment(21, 1, 100)
        assert await adjust_stock(
            provider.session, path, tenant_id=1, item_id=1, delta=11
        ) == Adjustment(21, 1, 100)

        local_stock = await provider.session.execute(_STOCK)
        assert [tuple(row) for row in local_stock] == [
            (1, 1, 21, 1),
            (1, 2, 21, 1),
            (2, 1, 90, 0),
            (2, 3, 100, 0),
        ]
        assert await _read_rows(db.migrator, _STOCK) == before
        assert await _read_rows(db.migrator, _AUDIT) == []
        handler_finished = True

    with session_provider_scope(provider), pytest.raises(IntegrityError) as failure:
        await execute(operation)

    assert handler_finished
    origin = failure.value.orig
    assert origin is not None
    assert getattr(origin, "sqlstate", None) == "23505"
    assert getattr(origin.__cause__, "constraint_name", None) == "stock_tenant_quantity_key"
    assert not provider.is_active
    assert await _read_rows(db.migrator, _STOCK) == before
    assert await _read_rows(db.migrator, _AUDIT) == []

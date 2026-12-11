import asyncio
from dataclasses import dataclass
from typing import cast

import pytest
from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from .conftest import FLOOR, INSTALLED, LEGACY, MIGRATOR, RUNTIME, RolloutDatabase
from .writers import Adjustment, adjust_stock

_SIGNATURE = "write_rollout.adjust_stock(integer,integer,bigint)"


@dataclass(frozen=True)
class _DatabaseState:
    oids: tuple[tuple[str, int], ...]
    stock: tuple[tuple[int, int, int, int], ...]
    marker: tuple[tuple[int, int], ...]
    audit: tuple[tuple[int, int, int, int], ...]


async def _database_state(db: RolloutDatabase) -> _DatabaseState:
    async with db.migrator.connect() as connection:
        tables = await connection.execute(
            text("""
            SELECT relname, oid FROM pg_catalog.pg_class
            WHERE relnamespace = CAST('write_rollout' AS regnamespace) AND relkind = 'r'
            ORDER BY relname
            """)
        )
        stock = await connection.execute(
            text("""
            SELECT tenant_id, item_id, quantity, revision FROM write_rollout.stock
            ORDER BY tenant_id, item_id
            """)
        )
        marker = await connection.execute(
            text("""
            SELECT tenant_id, epoch FROM write_rollout.marker ORDER BY tenant_id
            """)
        )
        audit = await connection.execute(
            text("""
            SELECT tenant_id, item_id, quantity, revision FROM write_rollout.audit
            ORDER BY tenant_id, item_id, revision
            """)
        )
        return _DatabaseState(
            tuple(cast(tuple[str, int], tuple(row)) for row in tables),
            tuple(cast(tuple[int, int, int, int], tuple(row)) for row in stock),
            tuple(cast(tuple[int, int], tuple(row)) for row in marker),
            tuple(cast(tuple[int, int, int, int], tuple(row)) for row in audit),
        )


async def _revision_and_function(db: RolloutDatabase) -> tuple[str, bool]:
    async with db.migrator.connect() as connection:
        row = (
            await connection.execute(
                text("""
            SELECT version_num, pg_catalog.to_regprocedure(:signature) IS NOT NULL
            FROM write_rollout.alembic_version
            """),
                {"signature": _SIGNATURE},
            )
        ).one()
        return cast(tuple[str, bool], tuple(row))


async def test_install_downgrade_reinstall(legacy_database: RolloutDatabase) -> None:
    db = legacy_database
    config = db.alembic_config()
    revisions = [
        (s.revision, s.down_revision) for s in ScriptDirectory.from_config(config).walk_revisions()
    ]
    assert revisions == [(INSTALLED, FLOOR), (FLOOR, None)]
    before = await _database_state(db)
    assert [name for name, _ in before.oids] == ["alembic_version", "audit", "marker", "stock"]
    assert before.stock == ((1, 1, 10, 0), (1, 2, 20, 0), (2, 1, 90, 0), (2, 3, 100, 0))
    assert before.marker == ((1, 100), (2, 900))
    assert before.audit == ()
    assert await _revision_and_function(db) == (FLOOR, False)

    await asyncio.to_thread(command.upgrade, config, INSTALLED)
    assert await _revision_and_function(db) == (INSTALLED, True)
    assert await _database_state(db) == before
    async with db.runtime.begin() as connection:
        assert await adjust_stock(
            connection, "function", tenant_id=1, item_id=1, delta=2
        ) == Adjustment(12, 1, 100)
    async with db.legacy.begin() as connection:
        assert await adjust_stock(
            connection, "legacy", tenant_id=1, item_id=1, delta=1
        ) == Adjustment(13, 2, 100)
    before_downgrade = await _database_state(db)
    assert before_downgrade.oids == before.oids

    await asyncio.to_thread(command.downgrade, config, FLOOR)
    assert await _revision_and_function(db) == (FLOOR, False)
    assert await _database_state(db) == before_downgrade
    with pytest.raises(RuntimeError, match="legacy rollback floor"):
        await asyncio.to_thread(command.downgrade, config, "base")
    assert await _revision_and_function(db) == (FLOOR, False)
    assert await _database_state(db) == before_downgrade

    async with db.legacy.begin() as connection:
        assert await adjust_stock(
            connection, "legacy", tenant_id=1, item_id=1, delta=3
        ) == Adjustment(16, 3, 100)
    before_reinstall = await _database_state(db)
    await asyncio.to_thread(command.upgrade, config, INSTALLED)
    assert await _revision_and_function(db) == (INSTALLED, True)
    assert await _database_state(db) == before_reinstall
    async with db.runtime.begin() as connection:
        assert await adjust_stock(
            connection, "function", tenant_id=1, item_id=1, delta=5
        ) == Adjustment(21, 4, 100)
    after = await _database_state(db)
    assert after.stock == ((1, 1, 21, 4), *before.stock[1:])
    assert after.audit == ((1, 1, 12, 1), (1, 1, 13, 2), (1, 1, 16, 3), (1, 1, 21, 4))


async def test_function_acl(rollout_database: RolloutDatabase) -> None:
    db = rollout_database
    for engine, role in ((db.migrator, MIGRATOR), (db.legacy, LEGACY), (db.runtime, RUNTIME)):
        async with engine.connect() as connection:
            row = (
                await connection.execute(
                    text("""
                SELECT current_user, session_user, rolsuper FROM pg_catalog.pg_roles
                WHERE rolname = current_user
                """)
                )
            ).one()
            assert tuple(row) == (role, role, False)

    async with db.migrator.connect() as connection:
        routine = (
            await connection.execute(
                text("""
            SELECT pg_catalog.pg_get_userbyid(proowner), prosecdef, CAST(provolatile AS text)
            FROM pg_catalog.pg_proc WHERE oid = pg_catalog.to_regprocedure(:signature)
            """),
                {"signature": _SIGNATURE},
            )
        ).one()
        assert tuple(routine) == (MIGRATOR, False, "v")
        grantees = await connection.scalars(
            text("""
            SELECT CASE WHEN acl.grantee = 0 THEN 'PUBLIC'
                        ELSE pg_catalog.pg_get_userbyid(acl.grantee) END
            FROM pg_catalog.pg_proc AS p
            CROSS JOIN LATERAL pg_catalog.aclexplode(
                coalesce(p.proacl, pg_catalog.acldefault('f', p.proowner))
            ) AS acl
            WHERE p.oid = pg_catalog.to_regprocedure(:signature)
                AND acl.privilege_type = 'EXECUTE'
            """),
            {"signature": _SIGNATURE},
        )
        assert set(grantees) == {MIGRATOR, RUNTIME}

    before = await _database_state(db)
    with pytest.raises(DBAPIError) as denied_execute:
        async with db.legacy.begin() as connection:
            await adjust_stock(connection, "function", tenant_id=1, item_id=1, delta=2)
    assert getattr(denied_execute.value.orig, "sqlstate", None) == "42501"
    assert await _database_state(db) == before

    async with db.runtime.begin() as connection:
        assert await adjust_stock(
            connection, "function", tenant_id=1, item_id=1, delta=2
        ) == Adjustment(12, 1, 100)
    before_revoke = await _database_state(db)
    assert before_revoke.audit == ((1, 1, 12, 1),)
    async with db.migrator.begin() as connection:
        await connection.execute(text("REVOKE SELECT ON write_rollout.marker FROM rollout_runtime"))

    with pytest.raises(DBAPIError) as denied_select:
        async with db.runtime.begin() as connection:
            await adjust_stock(connection, "function", tenant_id=1, item_id=1, delta=3)
    assert getattr(denied_select.value.orig, "sqlstate", None) == "42501"
    assert await _database_state(db) == before_revoke

"""Run in the patched service, with its original schema comparison and migration helpers."""

import asyncio
import difflib
import secrets
from collections.abc import Awaitable, Callable
from importlib import import_module
from pathlib import Path
from typing import NamedTuple

import pytest
from alembic import command
from alembic.config import Config
from alembic.operations import Operations
from alembic.operations.ops import AddColumnOp, DropColumnOp, MigrateOperation
from alembic.script import ScriptDirectory
from fast_ddd_adapter.orm import Base
from sqlalchemy import Table, make_url
from sqlalchemy.exc import DBAPIError
from testcontainers.community.postgres import PostgresContainer

from tests.runtime.conftest import alembic_config

ROOT = Path(__file__).parent
PRIMARY = "legacy_schema_version"
PEERS = {"seed_version": "seed_data", "process_version": "process_data"}
ROLES = ("schema_ddl", "seed_ddl", "process_ddl")
# These helpers exist only after applying the recipe.
migration = import_module("tests.runtime.test_migrations")
dump = import_module("tests.runtime.schema_dump")
query: Callable[..., Awaitable[list[tuple[object, ...]]]] = migration.query
TABLES = (*migration.LEGACY_TABLES, "billing.legacy_audit", f"public.{PRIMARY}")
PROTECTED = tuple(f"public.{t}" for pair in PEERS.items() for t in pair)


class Inventory(NamedTuple):
    ddl: list[str]
    permissions: list[str]
    versions: dict[str, list[tuple[object, ...]]]


def _login(url: str, role: str, password: str) -> str:
    return make_url(url).set(username=role, password=password).render_as_string(hide_password=False)


def _service(url: str) -> Config:
    config = alembic_config(url)
    config.set_main_option("version_table_schema", "public")
    return config


@pytest.fixture(scope="module")
async def password(postgres: PostgresContainer) -> str:
    secret = secrets.token_hex(16)
    for role in ROLES:
        await query(postgres.get_connection_url(), f"CREATE ROLE {role} LOGIN PASSWORD '{secret}'")
        for setting in ("statement_timeout", "lock_timeout"):
            await query(postgres.get_connection_url(), f"ALTER ROLE {role} SET {setting} = '5s'")
    return secret


async def _replay(postgres: PostgresContainer, password: str, name: str, *, deployed: bool) -> str:
    url: str = await migration.fresh_database(postgres.get_connection_url(), name)
    await query(url, "CREATE SCHEMA ticket AUTHORIZATION schema_ddl")
    for lane, role, version in zip(
        ("schema", "shared_seed", "shared_process"), ROLES, (PRIMARY, *PEERS), strict=True
    ):
        await query(url, f"GRANT CREATE ON DATABASE {name} TO {role}")
        await query(url, f"GRANT CREATE ON SCHEMA public TO {role}")
        login = _login(url, role, password)
        if lane == "schema" and not deployed:
            await asyncio.to_thread(command.upgrade, _service(login), migration.TAKEOVER_POINT)
        else:
            config = Config()
            config.set_main_option("script_location", str(ROOT))
            config.set_main_option("version_locations", str(ROOT / lane))
            config.set_main_option("path_separator", "os")
            config.set_main_option("version_table_schema", "public")
            config.set_main_option("version_table", version)
            config.set_main_option("sqlalchemy.url", login)
            await asyncio.to_thread(command.upgrade, config, "head")
        if lane == "schema":
            for statement in migration.LEGACY_ROWS:
                await query(login, statement)
            await query(login, "UPDATE ticket.ticket SET created_at = '2025-01-01 00:00:00+00'")
    assert await query(url, "SELECT id, type_code, amount FROM ticket.ticket") == [(1, "bug", 10)]
    assert await query(url, "SELECT id, value FROM public.seed_data") == [(1, "seed")]
    assert await query(url, "SELECT id, value FROM public.process_data") == [(1, "process")]
    return url


async def _inventory(postgres: PostgresContainer, url: str) -> Inventory:
    database = url.rsplit("/", 1)[1]
    options: list[str] = dump.dump_command(postgres.username, database)
    with_access = [arg for arg in options if arg not in {"--no-owner", "--no-privileges"}]
    result = postgres.exec(with_access)
    if result.exit_code:
        raise RuntimeError(result.output.decode())
    return Inventory(
        migration.database_schema(postgres, url),
        dump.schema(result.output.decode()),
        {
            table: await query(url, f"SELECT version_num FROM public.{table} ORDER BY 1")
            for table in (PRIMARY, *PEERS)
        },
    )


async def _snapshot(url: str, *, identities: bool = True) -> dict[str, object]:
    result: dict[str, object] = {}
    for table in (*TABLES, *PROTECTED):
        if identities:
            result[f"{table}.oid"] = await query(url, "SELECT to_regclass(:t)::oid", t=table)
        if table == f"public.{PRIMARY}":
            continue
        value = "to_jsonb(t) - 'note'" if table == "ticket.ticket" else "to_jsonb(t)"
        if identities and table in PROTECTED:
            value += ", xmin::text"
        result[table] = await query(url, f"SELECT {value} FROM {table} t ORDER BY 1")
    return result


async def _checked(
    postgres: PostgresContainer, url: str, password: str, expected: Inventory
) -> Config:
    config = _service(_login(url, ROLES[0], password))
    if config.get_main_option("version_table") != PRIMARY:
        raise RuntimeError(f"Expected public.{PRIMARY}")
    import_module("app.adapter.repository.models")
    reserved = {f"public.{PRIMARY}", *PROTECTED}
    for table in Base.metadata.tables.values():
        name = f"{table.schema or 'public'}.{table.name}"
        if name in reserved:
            raise RuntimeError(f"Conflicting model for {name}")

    actual = await _inventory(postgres, url)
    for source, live in ((expected.ddl, actual.ddl), (expected.permissions, actual.permissions)):
        if source != live:
            diff = difflib.unified_diff(source, live, "replay", "deployed", lineterm="")
            raise RuntimeError("Unverified schema or privileges:\n" + "\n".join(diff))
    if actual.versions != expected.versions:
        raise RuntimeError(f"Unexpected versions: {actual.versions}, expected {expected.versions}")

    login = config.get_main_option("sqlalchemy.url", "")
    role = await query(
        login,
        """
        SELECT current_user, current_schema FROM pg_roles r
        WHERE rolname = current_user AND NOT (rolsuper OR rolcreaterole OR rolbypassrls)
          AND NOT EXISTS (SELECT FROM pg_auth_members WHERE member = r.oid)
          AND NOT EXISTS (SELECT FROM pg_database WHERE datname = current_database()
                          AND datdba = r.oid)
        """,
    )
    if role != [(ROLES[0], "public")]:
        raise RuntimeError(f"Unsafe migration role or search path for {ROLES[0]}")
    return config


@pytest.fixture(scope="module")
async def reference(postgres: PostgresContainer, password: str) -> str:
    return await _replay(postgres, password, "rebuild", deployed=False)


async def test_shared_history(postgres: PostgresContainer, password: str, reference: str) -> None:
    url = await _replay(postgres, password, "deployed", deployed=True)
    initial = await _snapshot(url)
    assert await _snapshot(url, identities=False) == await _snapshot(reference, identities=False)
    expected = await _inventory(postgres, reference)
    assert expected.versions == {
        PRIMARY: [("legacy_0003",)],
        "seed_version": [("seed_0001",)],
        "process_version": [("process_0001",)],
    }
    assert await _inventory(postgres, url) == expected
    rebuilt = await _replay(postgres, password, "empty_rebuild", deployed=False)
    replay = _service(_login(rebuilt, ROLES[0], password))
    await asyncio.to_thread(command.upgrade, replay, "heads")
    heads = await _inventory(postgres, rebuilt)
    assert heads.versions == {
        **expected.versions,
        PRIMARY: sorted((v,) for v in ScriptDirectory.from_config(replay).get_heads()),
    }

    config = await _checked(postgres, url, password, expected)
    await asyncio.to_thread(command.upgrade, config, "heads")
    assert await _inventory(postgres, url) == heads
    assert await query(url, migration.NOTE_COLUMN) == [("note",)]
    assert await query(url, "SELECT note FROM ticket.ticket") == [(None,)]
    assert await _snapshot(url) == initial
    assert await _snapshot(url, identities=False) == await _snapshot(rebuilt, identities=False)
    before = await migration.sequence_counters(url)
    await asyncio.to_thread(command.check, await _checked(postgres, url, password, heads))
    assert await migration.sequence_counters(url) == before

    config = await _checked(postgres, url, password, heads)
    with pytest.raises(RuntimeError, match=migration.ROLLBACK_FLOOR_GUARD):
        await asyncio.to_thread(command.downgrade, config, migration.PAST_ROLLBACK_FLOOR)
    assert await _inventory(postgres, url) == heads
    assert await query(url, migration.NOTE_COLUMN) == [("note",)]
    assert await query(url, "SELECT note FROM ticket.ticket") == [(None,)]
    assert await _snapshot(url) == initial

    await asyncio.to_thread(command.downgrade, replay, migration.TAKEOVER_POINT)
    rolled = await _inventory(postgres, rebuilt)
    assert rolled.versions == {
        **expected.versions,
        PRIMARY: sorted((v,) for v in {migration.TAKEOVER_POINT, *migration.kernel_heads(replay)}),
    }
    config = await _checked(postgres, url, password, heads)
    await asyncio.to_thread(command.downgrade, config, migration.TAKEOVER_POINT)
    assert await _inventory(postgres, url) == rolled
    assert await query(url, migration.NOTE_COLUMN) == []
    assert await _snapshot(url) == initial
    config = await _checked(postgres, url, password, rolled)
    await asyncio.to_thread(command.upgrade, config, "heads")
    assert await _inventory(postgres, url) == heads
    assert await query(url, migration.NOTE_COLUMN) == [("note",)]
    assert await query(url, "SELECT note FROM ticket.ticket") == [(None,)]
    assert await _snapshot(url) == initial


@pytest.mark.parametrize(
    ("sql", "object_name"),
    [
        ("CREATE VIEW public.unclaimed AS SELECT 1 AS id", "unclaimed"),
        ("ALTER TABLE ticket.ticket ADD COLUMN rogue text", "rogue"),
        ("ALTER TABLE public.seed_data OWNER TO schema_ddl", "seed_data"),
        ("GRANT UPDATE ON public.process_data TO schema_ddl", "process_data"),
        ("UPDATE public.seed_version SET version_num = 'other'", "seed_version"),
        ("", "process_data"),
    ],
)
async def test_preflight_refuses_unproven_ownership(
    postgres: PostgresContainer, password: str, reference: str, sql: str, object_name: str
) -> None:
    url = await _replay(postgres, password, "ambiguous", deployed=True)
    if sql:
        await query(url, sql)
    duplicate = None if sql else Table(object_name, Base.metadata, schema="public")
    try:
        before = await _inventory(postgres, url), await _snapshot(url)
        expected = await _inventory(postgres, reference)
        with pytest.raises(RuntimeError, match=object_name):
            await _checked(postgres, url, password, expected)
        assert (await _inventory(postgres, url), await _snapshot(url)) == before
    finally:
        if duplicate is not None:
            Base.metadata.remove(duplicate)


@pytest.mark.parametrize(
    ("sql", "object_name", "downgrade"),
    [
        ("DROP TABLE public.seed_data", "seed_data", False),
        ("UPDATE public.process_data SET value = 'lost'", "process_data", False),
        ("UPDATE public.seed_version SET version_num = 'stamped'", "seed_version", False),
        ("DROP TABLE public.process_data", "process_data", True),
    ],
)
async def test_cross_lane_revision_rolls_back(
    postgres: PostgresContainer,
    password: str,
    reference: str,
    monkeypatch: pytest.MonkeyPatch,
    sql: str,
    object_name: str,
    downgrade: bool,
) -> None:
    url = await _replay(postgres, password, "forbidden", deployed=True)
    expected = await _inventory(postgres, reference)
    if downgrade:
        config = await _checked(postgres, url, password, expected)
        await asyncio.to_thread(command.upgrade, config, "heads")
        rebuilt = await _replay(postgres, password, "rollback_reference", deployed=False)
        await asyncio.to_thread(
            command.upgrade, _service(_login(rebuilt, ROLES[0], password)), "heads"
        )
        expected = await _inventory(postgres, rebuilt)
    before = await _snapshot(url)
    config = await _checked(postgres, url, password, expected)
    invoke = Operations.invoke

    def cross_lane(operations: Operations, action: MigrateOperation) -> object:
        result: object = invoke(operations, action)
        if isinstance(action, (AddColumnOp, DropColumnOp)) and action.table_name == "ticket":
            operations.execute(sql)
        return result

    monkeypatch.setattr(Operations, "invoke", cross_lane)
    move = command.downgrade if downgrade else command.upgrade
    target = migration.TAKEOVER_POINT if downgrade else "heads"
    with pytest.raises(DBAPIError, match=object_name) as refused:
        await asyncio.to_thread(move, config, target)
    assert getattr(refused.value.orig, "sqlstate", None) == "42501"
    assert await _inventory(postgres, url) == expected
    assert await _snapshot(url) == before


async def test_role_membership_is_not_in_the_schema_dump(
    postgres: PostgresContainer, password: str, reference: str
) -> None:
    url = await _replay(postgres, password, "membership", deployed=True)
    expected = await _inventory(postgres, reference)
    before = await _snapshot(url)
    await query(url, "GRANT process_ddl TO schema_ddl")
    try:
        with pytest.raises(RuntimeError, match=r"Unsafe migration role.*schema_ddl"):
            await _checked(postgres, url, password, expected)
        assert await _inventory(postgres, url) == expected
        assert await _snapshot(url) == before
    finally:
        await query(url, "REVOKE process_ddl FROM schema_ddl")

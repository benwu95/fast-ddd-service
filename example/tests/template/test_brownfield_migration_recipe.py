import asyncio
import importlib.util
import json
import re
import shutil
import subprocess
from collections.abc import Generator
from pathlib import Path
from types import ModuleType

import pytest
from alembic import command
from alembic.config import Config
from copier import VcsRef, run_update
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from testcontainers.community.postgres import PostgresContainer

from tests.template.support import ROOT, git, isolated_environment, run, service_copy, venv_entries

RECIPE = ROOT / "template/.agents/skills/fast-ddd/references/recipes/brownfield-migration.md"
FIXTURE = Path(__file__).with_name("brownfield")
TAKEOVER_POINT = "legacy_0003"
PAST_ROLLBACK_FLOOR = "legacy_0001"
ROLLBACK_FLOOR_GUARD = "legacy_0002 dropped ticket.legacy_flag and cannot be downgraded"
ORIGINAL_SCHEMA = "tests/runtime/legacy_schema.sql"
# path, version table schema, version table
LEGACY_PATHS = (
    ("schema", "ticket", "legacy_schema_version"),
    ("seed", "seed", "legacy_seed_version"),
)
LEGACY_TABLES = (
    "ticket.ticket_type",
    "ticket.ticket",
    "ticket.ticket_tag",
    "billing.charge",
    "billing.legacy_audit",
    "public.ticket_watcher",
    "seed.import_batch",
)
DEPLOYED_ROWS = (
    "INSERT INTO ticket.ticket (id, type_code, amount) VALUES (1, 'bug', 10), (2, 'task', 2.5)",
    "INSERT INTO ticket.ticket_tag (ticket_id, tag) VALUES (1, 'urgent'), (2, 'urgent')",
    "INSERT INTO billing.charge (ticket_id, amount) VALUES (1, 10), (2, 2.5)",
    "INSERT INTO billing.legacy_audit (ticket_id, note) VALUES (1, 'imported')",
    "INSERT INTO public.ticket_watcher (watcher, ticket_id) VALUES ('alice', 1), ('bob', 2)",
)
NOTE_COLUMN = (
    "SELECT column_name FROM information_schema.columns"
    " WHERE table_schema = 'ticket' AND table_name = 'ticket' AND column_name = 'note'"
)
VERSION_TABLES = (
    "SELECT table_schema, table_name FROM information_schema.columns"
    " WHERE column_name = 'version_num' ORDER BY 1, 2"
)
TICKET_MODEL = "app/adapter/repository/ticketing/ticket_model.py"
LEGACY_REVISIONS = "alembic/versions/legacy"
FIRST_LEGACY_REVISION = f"{LEGACY_REVISIONS}/legacy_0001_create_tickets.py"
# The header Alembic writes for a first revision, trailing space included; hooks must keep it.
FIRST_REVISION_HEADER = '"""create tickets\n\nRevision ID: legacy_0001\nRevises: \n"""\n\n'
# file, text, replacement, tests that must fail, tests that must pass, text in the output
DIFFERENCES = {
    "model primary key order": (
        TICKET_MODEL,
        'PrimaryKeyConstraint("tag", "ticket_id"',
        'PrimaryKeyConstraint("ticket_id", "tag"',
        {"test_primary_keys_follow_the_models"},
        {"test_models_have_no_pending_migration"},
        "",
    ),
    "default schema model primary key order": (
        TICKET_MODEL,
        'PrimaryKeyConstraint("watcher", "ticket_id"',
        'PrimaryKeyConstraint("ticket_id", "watcher"',
        {"test_primary_keys_follow_the_models"},
        {"test_models_have_no_pending_migration"},
        "",
    ),
    "model column type": (
        TICKET_MODEL,
        "amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))",
        "amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))",
        {"test_models_have_no_pending_migration"},
        set[str](),
        "",
    ),
    "model column nullable": (
        TICKET_MODEL,
        "label: Mapped[str] = mapped_column(Text)",
        "label: Mapped[str | None] = mapped_column(Text)",
        {"test_models_have_no_pending_migration"},
        set[str](),
        "",
    ),
    "model computed expression": (
        TICKET_MODEL,
        'Computed("round(amount * 1.05, 2)"',
        'Computed("round(amount * 1.06, 2)"',
        {"test_models_have_no_pending_migration"},
        set[str](),
        "",
    ),
    "revision primary key order": (
        FIRST_LEGACY_REVISION,
        "PRIMARY KEY (tag, ticket_id)",
        "PRIMARY KEY (ticket_id, tag)",
        {"test_primary_keys_follow_the_models", "test_migrations_rebuild_the_original_schema"},
        set[str](),
        "PRIMARY KEY (ticket_id, tag)",
    ),
    "revision default": (
        FIRST_LEGACY_REVISION,
        "DEFAULT now()",
        "DEFAULT statement_timestamp()",
        {"test_migrations_rebuild_the_original_schema"},
        set[str](),
        "statement_timestamp()",
    ),
    "original schema from another major version": (
        ORIGINAL_SCHEMA,
        "-- Dumped from database version 16.",
        "-- Dumped from database version 17.",
        {"test_original_schema_comes_from_this_postgresql_major"},
        {"test_migrations_rebuild_the_original_schema"},
        "",
    ),
}

pytestmark = pytest.mark.parametrize("generated_service", ["path"], indirect=True)


def recipe_patch() -> str:
    blocks = re.findall(r"^```diff\n(.*?)^```$", RECIPE.read_text(), re.MULTILINE | re.DOTALL)
    assert len(blocks) == 1
    return blocks[0]


def query(url: str, sql: str, **parameters: object) -> list[tuple[object, ...]]:
    async def execute() -> list[tuple[object, ...]]:
        engine = create_async_engine(url, isolation_level="AUTOCOMMIT")
        try:
            async with engine.connect() as connection:
                result = await connection.execute(text(sql), parameters)
                return [tuple(row) for row in result] if result.returns_rows else []
        finally:
            await engine.dispose()

    return asyncio.run(execute())


def legacy_database(server: str, name: str) -> str:
    """A database the legacy system deployed: both of its paths at their heads, with rows."""
    query(server, f"CREATE DATABASE {name}")
    url = server.rsplit("/", 1)[0] + f"/{name}"
    for path, schema, table in LEGACY_PATHS:
        config = Config()
        for option, value in (
            ("script_location", str(FIXTURE)),
            ("version_locations", str(FIXTURE / path)),
            ("version_table", table),
            ("version_table_schema", schema),
            ("path_separator", "os"),
            ("sqlalchemy.url", url),
        ):
            config.set_main_option(option, value)
        command.upgrade(config, "head")
    for statement in DEPLOYED_ROWS:
        query(url, statement)
    return url


def alembic(
    service: Path, url: str, *arguments: str, check: bool = True
) -> subprocess.CompletedProcess[str]:
    return run(
        service,
        str(service / ".venv/bin/fast-ddd-alembic"),
        *arguments,
        check=check,
        environment=isolated_environment(DATABASE_URL=url),
    )


def schema_dump_module(service: Path) -> ModuleType:
    """The service's own pg_dump options and filter."""
    spec = importlib.util.spec_from_file_location(
        "service_schema_dump", service / "tests/runtime/schema_dump.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def database_schema(service: Path, postgres: PostgresContainer, url: str) -> list[str]:
    module = schema_dump_module(service)
    result = postgres.exec(module.dump_command(postgres.username, url.rsplit("/", 1)[1]))
    assert result.exit_code == 0, result.output.decode()
    return module.schema(result.output.decode())


def kernel_heads(service: Path, url: str) -> set[str]:
    heads = {line.split()[0] for line in alembic(service, url, "heads").stdout.splitlines()}
    assert "service_0001" in heads
    return heads - {"service_0001"}


def versions(url: str) -> dict[str, set[object]]:
    return {
        table: {version for (version,) in query(url, f"SELECT version_num FROM {schema}.{table}")}
        for _, schema, table in LEGACY_PATHS
    }


def rows(url: str) -> dict[str, list[dict[str, object]]]:
    return {
        table: [
            json.loads(str(row))
            for (row,) in query(url, f"SELECT to_jsonb(t)::text FROM {table} t ORDER BY 1")
        ]
        for table in LEGACY_TABLES
    }


def table_oids(url: str) -> list[tuple[object, ...]]:
    return [
        (table, *query(url, "SELECT to_regclass(:name)::oid::bigint", name=table)[0])
        for table in LEGACY_TABLES
    ]


def sequence_counters(url: str) -> list[tuple[object, ...]]:
    return query(
        url,
        "SELECT schemaname, sequencename, last_value FROM pg_sequences ORDER BY 1, 2",
    )


@pytest.fixture(scope="module")
def postgres16_server() -> Generator[PostgresContainer]:
    with PostgresContainer("postgres:16", driver="asyncpg") as postgres:
        yield postgres


@pytest.fixture(scope="module")
def postgres16(postgres16_server: PostgresContainer) -> str:
    return postgres16_server.get_connection_url()


@pytest.fixture(scope="module")
def service(
    generated_service: Path,
    postgres16_server: PostgresContainer,
    postgres16: str,
    tmp_path_factory: pytest.TempPathFactory,
) -> Path:
    service = service_copy(generated_service, tmp_path_factory.mktemp("brownfield") / "service")
    git(service, "add", "--all")
    git(service, "commit", "-q", "-m", "generated")
    run_update(
        service,
        defaults=True,
        overwrite=True,
        quiet=True,
        vcs_ref=VcsRef.CURRENT,
        data={"initialize_service_baseline": False},
    )
    assert not (service / "alembic/versions/0000_service.py").exists()
    assert "initialize_service_baseline: false" in (service / ".copier-answers.yml").read_text()
    (service / LEGACY_REVISIONS).mkdir(parents=True)
    for revision in sorted((FIXTURE / "schema").glob("*.py")):
        shutil.copyfile(revision, service / LEGACY_REVISIONS / revision.name)
    first = service / FIRST_LEGACY_REVISION
    first.write_text(FIRST_REVISION_HEADER + first.read_text())
    patch = service.parent / "brownfield.diff"
    patch.write_text(recipe_patch())
    run(service, "git", "apply", str(patch))
    legacy_database(postgres16, "original")
    dump = schema_dump_module(service)
    exported = postgres16_server.exec(dump.dump_command(postgres16_server.username, "original"))
    assert exported.exit_code == 0, exported.output.decode()
    (service / ORIGINAL_SCHEMA).write_bytes(exported.output)
    return service


def test_original_schema_holds_only_the_takeover_schemas(service: Path) -> None:
    exported = (service / ORIGINAL_SCHEMA).read_text()

    for table in (
        "ticket.ticket",
        "ticket.ticket_tag",
        "billing.charge",
        "billing.legacy_audit",
        "public.ticket_watcher",
    ):
        assert f"CREATE TABLE {table} (" in exported, table
    assert "ticket.legacy_schema_version" in exported
    assert "seed." not in exported


def test_recipe_patch_passes_the_service_quality_gate(
    generated_service: Path, service: Path
) -> None:
    before = venv_entries(generated_service)
    exported = (service / ORIGINAL_SCHEMA).read_bytes()

    checked = run(
        service, "make", "check", check=False, timeout=300, environment=isolated_environment()
    )

    assert checked.returncode == 0, checked.stdout + checked.stderr
    assert (service / ORIGINAL_SCHEMA).read_bytes() == exported
    # Samples the whitespace hooks would rewrite, so that keeping the bytes proves the exclusion.
    assert (service / FIRST_LEGACY_REVISION).read_text().startswith(FIRST_REVISION_HEADER)
    assert exported.endswith(b"\n\n")
    legacy = {path: path.read_bytes() for path in (service / LEGACY_REVISIONS).glob("*.py")}
    legacy[service / ORIGINAL_SCHEMA] = exported
    git(service, "add", "--all")
    for hook in ("trailing-whitespace", "end-of-file-fixer"):
        hooks = run(
            service, "uv", "run", "--frozen", "pre-commit", "run", hook, "--all-files", check=False
        )
        assert hooks.returncode == 0, hooks.stdout + hooks.stderr
    assert {path: path.read_bytes() for path in legacy} == legacy
    assert venv_entries(generated_service) == before


def test_takeover_keeps_rows_tables_and_versions(
    service: Path, postgres16_server: PostgresContainer, postgres16: str
) -> None:
    url = legacy_database(postgres16, "takeover")
    before = (rows(url), table_oids(url), versions(url)["legacy_seed_version"])

    alembic(service, url, "upgrade", "heads")

    taken_over = rows(url)
    assert {row.pop("note") for row in taken_over["ticket.ticket"]} == {None}
    assert (taken_over, table_oids(url), versions(url)["legacy_seed_version"]) == before
    assert versions(url)["legacy_schema_version"] == {"service_0001", *kernel_heads(service, url)}
    assert query(url, VERSION_TABLES) == [
        ("seed", "legacy_seed_version"),
        ("ticket", "legacy_schema_version"),
    ]
    counters = sequence_counters(url)
    alembic(service, url, "check")
    taken_over_schema = database_schema(service, postgres16_server, url)
    assert sequence_counters(url) == counters
    assert not [line for line in taken_over_schema if "seed." in line]
    empty = postgres16.rsplit("/", 1)[0] + "/empty"
    query(postgres16, "CREATE DATABASE empty")
    alembic(service, empty, "upgrade", "heads")
    assert database_schema(service, postgres16_server, empty) == taken_over_schema


def test_downgrade_past_the_rollback_floor_is_refused(
    service: Path, postgres16_server: PostgresContainer, postgres16: str
) -> None:
    url = legacy_database(postgres16, "floor")
    alembic(service, url, "upgrade", "heads")
    before = (versions(url), database_schema(service, postgres16_server, url))

    refused = alembic(service, url, "downgrade", PAST_ROLLBACK_FLOOR, check=False)

    assert refused.returncode != 0
    assert ROLLBACK_FLOOR_GUARD in refused.stdout + refused.stderr
    assert (versions(url), database_schema(service, postgres16_server, url)) == before
    alembic(service, url, "downgrade", TAKEOVER_POINT)
    assert versions(url)["legacy_schema_version"] == {TAKEOVER_POINT, *kernel_heads(service, url)}
    assert query(url, NOTE_COLUMN) == []
    alembic(service, url, "upgrade", "heads")
    assert query(url, NOTE_COLUMN) == [("note",)]
    assert (versions(url), database_schema(service, postgres16_server, url)) == before
    alembic(service, url, "check")


@pytest.mark.parametrize("difference", DIFFERENCES)
def test_differences_fail_the_service_migration_tests(service: Path, difference: str) -> None:
    path, original, replacement, failing, passing, output = DIFFERENCES[difference]
    target = service / path
    source = target.read_text()
    assert source.count(original) == 1
    target.write_text(source.replace(original, replacement))
    try:
        result = run(
            service,
            str(service / ".venv/bin/python"),
            "-m",
            "pytest",
            "tests/runtime/test_migrations.py",
            "-p",
            "no:cacheprovider",
            "-rA",
            check=False,
            timeout=300,
        )
    finally:
        target.write_text(source)

    report = result.stdout + result.stderr
    failed = set(re.findall(r"^FAILED \S+::(test_\w+)", report, re.MULTILINE))
    passed = set(re.findall(r"^PASSED \S+::(test_\w+)", report, re.MULTILINE))
    assert result.returncode != 0, report
    assert failing <= failed, report
    assert passing <= passed, report
    assert output in report


def test_shared_schema_in_generated_service(service: Path, tmp_path: Path) -> None:
    isolated = service_copy(service, tmp_path / "shared")
    package = "tests/runtime/brownfield"
    source = isolated / ".agents/skills/fast-ddd/references/example/tests/template/brownfield"
    shutil.copytree(source, isolated / package)
    run(isolated, "uv", "run", "--frozen", "pyright", "--project", "pyrightconfig.json", package)
    run(
        isolated,
        "uv",
        "run",
        "--frozen",
        "python",
        "-m",
        "pytest",
        "-q",
        f"{package}/shared_cases.py",
        timeout=240,
    )

# Recipe: take over an existing PostgreSQL database

Add this only when the user asks for a service that takes over a PostgreSQL database already deployed and migrated by Alembic. A new service starts from the template's empty-database baseline and needs none of it.

## When to use

- The service replaces or absorbs a system whose database is in production and whose schema history is a chain of Alembic revisions (the schema path). The service keeps that history, its version table and its data, and continues with its own revisions.
- In the dedicated-schema example the unit of takeover is a PostgreSQL schema: the service takes over a set of schemas (the takeover schemas) and becomes the only tool that migrates them. The legacy system's other Alembic paths, such as seed data, keep their own version tables and objects in schemas the service does not take over.
- Not for a database without Alembic history, not for copying data into a new database (a data migration), and not when a database already recorded the template baseline `service_0000`.

Use it only when all four premises hold; if one does not, the recipe does not apply.

1. **Every object has one verified path.** Include every schema the target path writes to. In the dedicated example those schemas hold only that path's objects. For multiple paths in one schema use the Shared schema variant below. Check: inventory each path in step 1 and compare the full deployed export against a replay of all paths in scope.
2. **The takeover schemas depend on no other schema.** No foreign key, column type, default, view or function body in them refers to a schema outside the set. Check: review the inventory of step 1; the common forms (foreign keys, types, views) also make the rebuild on an empty database fail.
3. **Nothing in the connection's default schema collides with the kernel.** The kernel's migrations create their tables and functions in the default schema (`public` unless the role's `search_path` says otherwise). When the takeover schemas include the default schema, no legacy object may have one of their names (the revisions in `fast_ddd_adapter.migrations.versions`). Check: `SHOW search_path` and the names in step 1; a collision makes `upgrade heads` fail in step 8.
4. **The original export and the tests use the same PostgreSQL major version.** pg_dump prints PostgreSQL's own catalog, whose output changes between major versions, so nothing is normalized. Check: the migration tests compare the major version in the export's header with the test server's.

## Files to change

- `.copier-answers.yml` and `alembic/versions/0000_service.py`, through `copier update` only (step 3).
- `alembic/versions/legacy/`: the schema path's revisions, copied unchanged; `alembic/versions/`: the first service revision.
- `alembic.ini`: `version_table`, `version_table_schema`, `takeover_schemas` and `recursive_version_locations`, the only place that names them.
- `alembic/env.py`: the required settings, what the legacy `env.py` ran before `context.configure`, and an `include_name` that compares only the tables the models declare in the takeover schemas.
- `ruff.toml` and `.pre-commit-config.yaml`: leave the legacy revisions and the original schema export as they are.
- `app/adapter/repository/models.py` and one model module per bounded context that takes over tables.
- `tests/runtime/schema_dump.py` (new), `tests/runtime/legacy_schema.sql` (new, exported once), `tests/runtime/test_migrations.py`, and the PostgreSQL image in `tests/runtime/conftest.py`.

## Rules to load

- `references/rules/testing.md`: migrations, `filterwarnings = error` and the testcontainers database.
- `references/rules/layering.md`: models stay in `app/adapter/repository/`.
- `references/rules/time-and-serialization.md`: column types for time and money.

## Reference code

- `references/example/app/adapter/repository/models.py`: how a service lists its model modules.
- `references/example/app/adapter/repository/billing/invoice_model.py`: a model module with explicit names.
- `references/example/alembic/versions/2026_10_18_0000-3f6a1c2d9b10_create_billing_invoice.py`: a service revision.
- The worked example below: a legacy system whose schema path owns the `ticket` and `billing` schemas and a table in the default schema `public`, with its version table `ticket.legacy_schema_version`, and whose seed path keeps `seed.legacy_seed_version` and its own tables in the `seed` schema.

## Steps

1. **Inventory the existing database.** For every Alembic path of the legacy system, record its version table and the schema it lives in, the schemas the path creates objects in, and its revision graph (`alembic history` in the legacy repository; `SELECT version_num FROM <schema>.<version table>` in each environment). The schemas the schema path creates objects in are the takeover schemas. Record what the legacy `env.py` runs before `context.configure`, such as creating the version table's schema. Name two revisions on the schema path. The takeover point is the legacy head every deployed database is at: service revisions continue from it and never go below it, because legacy downgrades may destroy data even where nothing guards them. The rollback floor is the highest legacy revision at or below the takeover point whose downgrade raises (a guard): a downgrade past it must keep failing. If no legacy downgrade raises, there is no rollback floor: delete the rollback floor constants and test from the worked example.
2. **Confirm the premises.** Go through the four premises in "When to use" with the inventory. If one does not hold, stop: fix the legacy side first (for example, move another path's objects out of a takeover schema with a legacy revision and a new takeover point), or do not use this recipe.
3. **Turn off the service baseline.** With a clean working tree, run `uvx --python 3.13.12 --from copier==9.19.1 copier update --defaults --data initialize_service_baseline=false --vcs-ref=:current:`. It records the answer and deletes `alembic/versions/0000_service.py`; recreate `alembic/versions/` if Git dropped the empty directory. Never edit `.copier-answers.yml` by hand, and never only delete the baseline: with the answer still true, a later update recreates it.
4. **Copy the legacy revisions unchanged.** Copy the schema path's revision files into `alembic/versions/legacy/` byte for byte, commit them, and record each file's SHA-256 (`shasum -a 256 <file>`). The worked example keeps ruff and the pre-commit hooks out of that directory; otherwise the whitespace hooks rewrite, for example, the trailing space Alembic leaves after `Revises:` in a first revision. If a revision must change to run with the service's Alembic or SQLAlchemy, keep its `revision` and `down_revision`, change only what fails, and record the original SHA-256 and the exact change in the commit that makes it.
5. **Apply the worked example.** From the service root, save the block in "Worked example" as a file and run `git apply <file>`. Then replace what comes from the example legacy system: in `alembic.ini`, `version_table`, `version_table_schema` and `takeover_schemas` (space-separated); in `alembic/env.py`, the statement that runs before `context.configure`, so that it matches what the legacy `env.py` ran; the constants at the top of `tests/runtime/test_migrations.py`; the PostgreSQL image in `tests/runtime/conftest.py`; the models; and the first service revision (it follows the takeover point and carries `branch_labels = ("service",)`; Alembic applies the label to the legacy ancestors, so `make migration` keeps working). `recursive_version_locations` lets Alembic find the revisions in `alembic/versions/legacy/`. If the template files were customized and the patch does not apply, make the same changes by hand.
6. **Register models in stages.** Declare models only for the tables the service takes over now, each with its schema as `{"schema": ...}` in `__table_args__` (none for a table in the default schema, which Alembic reflects as no schema, like the kernel's tables) and every name the database uses (constraints, indexes, sequences), with the column types, nullability and defaults it has; the Comparison boundaries below say how to write each case. `include_name` in `alembic/env.py` reflects only the default schema and the takeover schemas, and only the tables on `Base.metadata`, by schema-qualified name; every other table, such as a legacy table not taken over yet or a version table, is skipped before reflection and never proposed for dropping. A model can only reference tables that are models too (SQLAlchemy raises `NoReferencedTableError` otherwise), so take over a table together with the tables its foreign keys reference.
7. **Export the original schema.** From a copy of production at the takeover point, run pg_dump of the same major version with the options `tests/runtime/schema_dump.py` prints (its docstring shows the command) into `tests/runtime/legacy_schema.sql`, commit the file unchanged, and set the PostgreSQL image in `tests/runtime/conftest.py` to that major version. Export every other deployed environment the same way and compare it with `uv run --frozen python -m tests.runtime.schema_dump tests/runtime/legacy_schema.sql <export>`; a difference is resolved on the legacy side before the takeover, never by a service revision. Never regenerate the committed file from the service's migrations and never edit it.
8. **Check, then take over.** Run `make check`. Then, against a copy of a deployed database, run `uv run --frozen fast-ddd-alembic upgrade heads` and `uv run --frozen fast-ddd-alembic check`, and confirm that the rows are unchanged, that the legacy version table holds the service and kernel heads, and that no other version table appeared. Take over each environment the same way, then stop running the legacy repository's migrations for the schema path; the other paths keep running.

## Shared schema

Use this variant when several independent Alembic paths write to the same schema. Take over one path. Keep the entire schema as the unit of comparison. Follow steps 1–7 with the inventory and rebuild below. Replace the direct commands in step 8 with the guarded run below.

### Ownership and prerequisites

- Record **every** path, dedicated login, version table, head, immutable revision hashes, objects (including unmodeled objects), dependencies and grants. Reconcile the inventory with an independent replay under those logins and the original, read-only deployment export. An object's path must agree with both its creating history and its owner. Reject unknown objects, conflicting claims, a shared owner or a model for a peer or version table. A name prefix or an Alembic version row alone proves no ownership.
- Preserve dependencies within a path, including its own sequences, constraints and foreign keys. Reject cross-path dependencies in either direction, including triggers, functions, grants and data writes. Review the SQL and Python revisions and catalog dependencies before running them. In particular the original example's seed revision writes to `ticket.ticket_type` and is unsuitable here. The shared fixture seeds that table on the main path.
- Use trusted, reviewed, transactional revisions under separate non-owner logins for the database and shared schema. Each login owns its own objects only. Verify effective privileges, role memberships, default privileges and search paths. No superuser, role switching, elevated functions or peer writes. Do not rely on table permissions to contain arbitrary code, cascading dependencies or changes outside the transaction. Stop if any prerequisite cannot be proven. Freeze writes, schema changes and role changes across all paths from export through verification.

### Rebuild and guarded run

1. Keep the original export in step 7. In an empty scratch database provision the same schemas and roles. Replay the primary history to its takeover point, then each independent path to its recorded head with its own configuration. Retain their original version tables. Compare all version rows and the full `pg_dump` using the worked example's options. Repeat the dump with owner and privilege output enabled. Reconcile both against the deployment, using the same tool version and roles. Never remove peer objects from either comparison.
2. In this example the three version tables are `public.legacy_schema_version`, `public.seed_version` and `public.process_version`. Provision `ticket` for the primary login before replay. It creates `billing`, and all paths create objects in `public`. The fixture overrides `version_table_schema` on the service Config so the dedicated-schema example can still run. In an adopting service set it in `alembic.ini` and adapt the empty-database setup and the original-schema rebuild test to replay all paths before comparing the export. Keep peer revisions out of service version locations.
3. Rehearse on a copy first. Save the independent inventory at each permitted source and destination state. Before **each** upgrade, autogenerate check or downgrade, run the checks in `_checked` against the appropriate source inventory. Use a read-only inventory connection and hand only the restricted service Config to Alembic. The example uses the disposable container's admin connection for inspection. Raw CLI calls bypass this preflight. Reflect only registered target models. Review generated SQL for ownership and dependencies.
4. Upgrade to `heads`. Confirm the target holds the service and kernel heads. Compare the destination inventory and all existing rows and table OIDs. Check the peer versions and data after every step, including refusal. Across databases compare structure, versions and fixture data, never OIDs. Downgrade only to the takeover point (the kernel stays at its head), then upgrade again. Test the legacy floor only on a disposable copy. Do not stamp, disable the guard or use autocommit. On any discrepancy halt and reconcile the actual state before retrying.

### Reproduce on a disposable service

Use a fresh copy of the worked example with its patch and original revisions. The sample histories are in `references/example/tests/template/brownfield/`. To prepare step 4 for this example, copy only that directory's `schema/*.py` to `alembic/versions/legacy/`. The shared tests use a new PostgreSQL 16 container, including test-only logins and scratch databases. Never point these helpers at a deployed database.

```sh
cp -R .agents/skills/fast-ddd/references/example/tests/template/brownfield tests/runtime/brownfield
uv run --frozen pyright --project pyrightconfig.json tests/runtime/brownfield
uv run --frozen python -m pytest -q tests/runtime/brownfield/shared_cases.py
```

Run this file explicitly alongside the original migration suite. `shared_cases.py` compares the original environment to a service rebuild, exercises the floor and rejects catalog drift, conflicting models, owner, ACL, role and version changes. Injected operations after the service's column change attempt peer DDL, data writes and version changes. PostgreSQL must refuse the operation and the entire migration must roll back.

## Comparison boundaries

`fast-ddd-alembic check` compares the models with the reflected database; it does not see everything. Each row names what it misses and which check covers it. Measured with alembic 1.20.1 and SQLAlchemy 2.1.10; a change in either can move a boundary.

| Difference | What Alembic check does | Caught by |
|---|---|---|
| Split DDL | A primary key and a unique constraint on the same column, added in separate legacy revisions, reflect as two constraints; the model declares both with their names and the check passes. A revision generated from the models would create them in one statement instead. | The legacy revisions stay as they were; the schema comparison at the takeover point checks the constraint names and definitions. |
| Composite primary key order | Not compared: a model whose key columns are in another order passes. `primary_key=True` on the columns orders them by declaration, so declare the key with `PrimaryKeyConstraint` in the database's order. | The primary key test compares each model's key with the reflected key columns, in order. |
| Owned sequence default | Alembic drops the reflected default of an `integer` or `bigint` column that owns its sequence (`serial`, `bigserial`), and never compares the default of the primary key's autoincrement column. On any other such column, declaring the default in the model reports a difference on every run, so the model declares none. | The schema comparison checks the column default and the sequence's owner. |
| Non-owned sequence default | Alembic drops `::regclass` from the reflected `nextval('<sequence>'::regclass)` before comparing. When the model's text still differs, for example because it keeps `::regclass`, Alembic evaluates both expressions: each call advances the sequence, and two `nextval()` results never match, so the check also reports a difference. Write the default as the reflected text without `::regclass`: `nextval('<schema>.<sequence>')`, or `nextval('<sequence>')` for a sequence in the default schema, which PostgreSQL prints unqualified. | The sequence counter test checks that `last_value` is unchanged after the check and the schema dump. |
| Computed expression | Reports no difference. Alembic drops whitespace, parentheses and quotes and ignores case before comparing, so expressions that differ only there pass; any other difference makes it warn that a Computed default cannot be modified. The command line check passes; in pytest, `filterwarnings = error` turns the warning into a failure of the pending migration test. | A model expression that differs from the database in more than whitespace, parentheses, quotes or case: the pending migration test, through `filterwarnings`. Parentheses alone are not compared (`(amount + 1) * 2` against `amount + 1 * 2` passes), so copy the revision's expression. A revision that differs from the original: the schema comparison. |

## Worked example

The patch below applies to a service generated by this template version with `initialize_service_baseline=false` and the legacy revisions in `alembic/versions/legacy/`. It sets the version table and the takeover schemas, compares only the tables the models declare, declares the taken-over tables, adds the first service revision and replaces the migration tests with tests that compare against the original schema export.

```diff
diff --git a/.pre-commit-config.yaml b/.pre-commit-config.yaml
index 8ff05f6..8487775 100644
--- a/.pre-commit-config.yaml
+++ b/.pre-commit-config.yaml
@@ -1,6 +1,8 @@
 default_install_hook_types:
 - pre-commit
 - commit-msg
+# The legacy revisions and the original schema export stay byte for byte as they were.
+exclude: ^(alembic/versions/legacy/|tests/runtime/legacy_schema\.sql$)
 repos:
 - repo: https://github.com/pre-commit/pre-commit-hooks
   rev: v6.0.0
diff --git a/alembic.ini b/alembic.ini
index e6e749a..3502399 100644
--- a/alembic.ini
+++ b/alembic.ini
@@ -4,6 +4,14 @@ script_location = %(here)s/alembic
 prepend_sys_path = .
 version_locations = %(here)s/alembic/versions
 path_separator = os
+# The legacy schema path's version table and its PostgreSQL schema, and the schemas this
+# service took over (space-separated, the default schema included when taken over);
+# alembic/env.py and tests/runtime/schema_dump.py read them.
+version_table = legacy_schema_version
+version_table_schema = ticket
+takeover_schemas = public ticket billing
+# The legacy revisions live in alembic/versions/legacy/, unchanged.
+recursive_version_locations = true
 file_template = %%(year)d_%%(month).2d_%%(day).2d_%%(hour).2d%%(minute).2d-%%(rev)s_%%(slug)s

 [loggers]
diff --git a/alembic/env.py b/alembic/env.py
index 39555d4..76bd7da 100644
--- a/alembic/env.py
+++ b/alembic/env.py
@@ -4,9 +4,10 @@ import os
 from logging.config import fileConfig

 from alembic import context
+from alembic.runtime.environment import NameFilterParentNames, NameFilterType
 from fast_ddd_adapter.migrations import include_object, render_item
 from fast_ddd_adapter.orm import Base
-from sqlalchemy import Connection
+from sqlalchemy import Connection, text
 from sqlalchemy.ext.asyncio import create_async_engine

 # Registers every table on Base.metadata; the service lists its model modules there.
@@ -16,18 +17,56 @@ config = context.config
 if config.config_file_name is not None and config.attributes.get("configure_logging", True):
     fileConfig(config.config_file_name)

+# The legacy version table, its schema and the schemas taken over, set in alembic.ini. Required:
+# without them Alembic would create an alembic_version table and treat the deployed database as
+# empty.
+VERSION_TABLE = config.get_main_option("version_table")
+VERSION_TABLE_SCHEMA = config.get_main_option("version_table_schema")
+TAKEOVER_SCHEMAS = frozenset((config.get_main_option("takeover_schemas") or "").split())
+if not (VERSION_TABLE and VERSION_TABLE_SCHEMA and TAKEOVER_SCHEMAS):
+    raise RuntimeError(
+        "alembic.ini must set version_table, version_table_schema and takeover_schemas"
+    )
+
+
+def include_name(
+    name: str | None, type_: NameFilterType, parent_names: NameFilterParentNames
+) -> bool:
+    """Alembic ``include_name``: compare only the tables the models declare.
+
+    Reflection covers the default schema, where the kernel's tables are, and the schemas taken
+    over; Alembic names the default schema None, so its tables match models without a schema.
+    Every other table, such as a legacy table not taken over yet or a version table, is skipped
+    before reflection, so autogenerate never proposes to drop it; tests/runtime/test_migrations.py
+    compares the schemas taken over with pg_dump instead.
+    """
+    if type_ == "schema":
+        return name is None or name in TAKEOVER_SCHEMAS
+    if type_ == "table":
+        return parent_names["schema_qualified_table_name"] in Base.metadata.tables
+    return True
+

 def database_url() -> str:
     return config.get_main_option("sqlalchemy.url") or os.environ["DATABASE_URL"]


 def run_migrations(connection: Connection) -> None:
+    # As the legacy env.py did: Alembic creates the version table before the first revision runs.
+    connection.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{VERSION_TABLE_SCHEMA}"'))
+    # Committed before configure: Alembic treats an open transaction as the caller's and then
+    # ignores transaction_per_migration and refuses autocommit_block().
+    connection.commit()
     context.configure(
         connection=connection,
         target_metadata=Base.metadata,
         compare_type=True,
         compare_server_default=True,
         include_object=include_object,
+        include_schemas=True,
+        include_name=include_name,
+        version_table=VERSION_TABLE,
+        version_table_schema=VERSION_TABLE_SCHEMA,
         render_item=render_item,
     )
     with context.begin_transaction():
@@ -37,8 +76,10 @@ def run_migrations(connection: Connection) -> None:
 async def run_online() -> None:
     engine = create_async_engine(database_url())
-    async with engine.connect() as connection:
-        await connection.run_sync(run_migrations)
-        await connection.commit()
-    await engine.dispose()
+    try:
+        async with engine.connect() as connection:
+            await connection.run_sync(run_migrations)
+            await connection.commit()
+    finally:
+        await engine.dispose()


@@ -48,6 +89,10 @@ if context.is_offline_mode():
         target_metadata=Base.metadata,
         literal_binds=True,
         include_object=include_object,
+        include_schemas=True,
+        include_name=include_name,
+        version_table=VERSION_TABLE,
+        version_table_schema=VERSION_TABLE_SCHEMA,
         render_item=render_item,
     )
     with context.begin_transaction():
diff --git a/alembic/versions/2026_12_06_0000-service_0001_add_ticket_note.py b/alembic/versions/2026_12_06_0000-service_0001_add_ticket_note.py
new file mode 100644
index 0000000..327a0f0
--- /dev/null
+++ b/alembic/versions/2026_12_06_0000-service_0001_add_ticket_note.py
@@ -0,0 +1,24 @@
+"""add ticket note
+
+Revision ID: service_0001
+Revises: legacy_0003
+Create Date: 2026-12-06 00:00:00.000000
+
+"""
+
+import sqlalchemy as sa
+from alembic import op
+
+revision = "service_0001"
+down_revision = "legacy_0003"
+# The first service revision carries the label; Alembic applies it to the legacy ancestors too.
+branch_labels = ("service",)
+depends_on = None
+
+
+def upgrade() -> None:
+    op.add_column("ticket", sa.Column("note", sa.Text(), nullable=True), schema="ticket")
+
+
+def downgrade() -> None:
+    op.drop_column("ticket", "note", schema="ticket")
diff --git a/app/adapter/repository/billing/__init__.py b/app/adapter/repository/billing/__init__.py
new file mode 100644
index 0000000..e69de29
diff --git a/app/adapter/repository/billing/charge_model.py b/app/adapter/repository/billing/charge_model.py
new file mode 100644
index 0000000..c8683e9
--- /dev/null
+++ b/app/adapter/repository/billing/charge_model.py
@@ -0,0 +1,16 @@
+from decimal import Decimal
+
+from fast_ddd_adapter.orm import Base
+from sqlalchemy import BigInteger, ForeignKey, Numeric
+from sqlalchemy.orm import Mapped, mapped_column
+
+
+class ChargeModel(Base):
+    __tablename__ = "charge"
+    __table_args__ = {"schema": "billing"}  # noqa: RUF012
+
+    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
+    ticket_id: Mapped[int] = mapped_column(
+        BigInteger, ForeignKey("ticket.ticket.id", name="fk_charge_ticket_id")
+    )
+    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
diff --git a/app/adapter/repository/models.py b/app/adapter/repository/models.py
index e69de29..91028e0 100644
--- a/app/adapter/repository/models.py
+++ b/app/adapter/repository/models.py
@@ -0,0 +1,6 @@
+"""Every ORM model module; Alembic's env.py imports this so all tables reach Base.metadata."""
+
+from app.adapter.repository.billing import charge_model
+from app.adapter.repository.ticketing import ticket_model
+
+MODEL_MODULES = (ticket_model, charge_model)
diff --git a/app/adapter/repository/ticketing/__init__.py b/app/adapter/repository/ticketing/__init__.py
new file mode 100644
index 0000000..e69de29
diff --git a/app/adapter/repository/ticketing/ticket_model.py b/app/adapter/repository/ticketing/ticket_model.py
new file mode 100644
index 0000000..c544d7e
--- /dev/null
+++ b/app/adapter/repository/ticketing/ticket_model.py
@@ -0,0 +1,74 @@
+from decimal import Decimal
+
+import pendulum
+from fast_ddd_adapter.orm import Base
+from sqlalchemy import (
+    BigInteger,
+    Computed,
+    ForeignKey,
+    Index,
+    Numeric,
+    PrimaryKeyConstraint,
+    Text,
+    UniqueConstraint,
+    text,
+)
+from sqlalchemy.orm import Mapped, mapped_column
+
+
+class TicketTypeModel(Base):
+    __tablename__ = "ticket_type"
+    # The legacy schema added this constraint after the primary key, in a later revision.
+    __table_args__ = (UniqueConstraint("code", name="uq_ticket_type_code"), {"schema": "ticket"})
+
+    code: Mapped[str] = mapped_column(Text, primary_key=True)
+    label: Mapped[str] = mapped_column(Text)
+
+
+class TicketModel(Base):
+    __tablename__ = "ticket"
+    __table_args__ = (Index("ix_ticket_created_at", "created_at"), {"schema": "ticket"})
+
+    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
+    type_code: Mapped[str] = mapped_column(
+        Text, ForeignKey("ticket.ticket_type.code", name="fk_ticket_type_code")
+    )
+    # A serial column: Alembic ignores a default from a sequence the column owns, so the model
+    # declares none; the schema comparison checks it.
+    number: Mapped[int]
+    # Written as Alembic renders it, without ::regclass: a textual mismatch makes Alembic compare
+    # by running both expressions, and nextval() would advance the sequence.
+    batch_no: Mapped[int] = mapped_column(server_default=text("nextval('ticket.ticket_batch_seq')"))
+    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
+    amount_with_tax: Mapped[Decimal | None] = mapped_column(
+        Numeric(12, 2), Computed("round(amount * 1.05, 2)", persisted=True)
+    )
+    created_at: Mapped[pendulum.DateTime] = mapped_column(server_default=text("now()"))
+    note: Mapped[str | None] = mapped_column(Text)
+
+
+class TicketTagModel(Base):
+    __tablename__ = "ticket_tag"
+    # The legacy key starts with tag; primary_key=True on the columns would give (ticket_id, tag).
+    __table_args__ = (
+        PrimaryKeyConstraint("tag", "ticket_id", name="pk_ticket_tag"),
+        {"schema": "ticket"},
+    )
+
+    ticket_id: Mapped[int] = mapped_column(
+        BigInteger, ForeignKey("ticket.ticket.id", name="fk_ticket_tag_ticket_id")
+    )
+    tag: Mapped[str] = mapped_column(Text)
+
+
+class TicketWatcherModel(Base):
+    __tablename__ = "ticket_watcher"
+    # In the connection's default schema, like the kernel's tables: Alembic reflects that schema
+    # as None, so the model declares no schema, and the sequence in nextval() is unqualified.
+    __table_args__ = (PrimaryKeyConstraint("watcher", "ticket_id", name="pk_ticket_watcher"),)
+
+    watcher: Mapped[str] = mapped_column(Text)
+    ticket_id: Mapped[int] = mapped_column(
+        BigInteger, ForeignKey("ticket.ticket.id", name="fk_ticket_watcher_ticket_id")
+    )
+    position: Mapped[int] = mapped_column(server_default=text("nextval('ticket_watcher_seq')"))
diff --git a/ruff.toml b/ruff.toml
index 2ed25e0..1bfae73 100644
--- a/ruff.toml
+++ b/ruff.toml
@@ -1,7 +1,8 @@
 line-length = 100
 target-version = "py313"
 src = [".", "tests"]
-extend-exclude = [".agents"]
+# Revisions taken over from the legacy system stay byte for byte as they were.
+extend-exclude = [".agents", "alembic/versions/legacy"]

 [lint]
 select = ["E", "F", "W", "I", "B", "UP", "SIM", "RUF", "DTZ", "TID", "ASYNC", "PT", "RET", "ARG", "N"]
diff --git a/tests/runtime/conftest.py b/tests/runtime/conftest.py
index 1d58568..c822896 100644
--- a/tests/runtime/conftest.py
+++ b/tests/runtime/conftest.py
@@ -27,7 +27,9 @@ def alembic_config(database_url: str) -> Config:

 @pytest.fixture(scope="session")
 def postgres() -> Generator[PostgresContainer]:
-    with PostgresContainer("postgres:18", driver="asyncpg") as container:
+    # The major version of the database the service took over: pg_dump, which the schema
+    # comparison runs in this container, prints differently between major versions.
+    with PostgresContainer("postgres:16", driver="asyncpg") as container:
         yield container


diff --git a/tests/runtime/schema_dump.py b/tests/runtime/schema_dump.py
new file mode 100644
index 0000000..99b94b9
--- /dev/null
+++ b/tests/runtime/schema_dump.py
@@ -0,0 +1,69 @@
+"""The schemas this service took over, as pg_dump prints them, to compare with the original.
+
+pg_dump must have the server's major version, so the tests run it inside their PostgreSQL
+container. Export the original once, from a copy of production on that same major version,
+with the options this module prints; the connection comes from the PG* environment variables,
+so the password stays out of the process list. PGHOST must be reachable from the container:
+localhost and a socket path there mean the container itself.
+
+    docker run --rm -e PGHOST -e PGPORT -e PGUSER -e PGPASSWORD -e PGDATABASE \\
+        postgres:<major> pg_dump $(uv run --frozen python -m tests.runtime.schema_dump --options) \\
+        >| tests/runtime/legacy_schema.sql
+
+Compare two exports, such as the committed one and another environment's, with:
+
+    uv run --frozen python -m tests.runtime.schema_dump tests/runtime/legacy_schema.sql other.sql
+"""
+
+import difflib
+import sys
+from pathlib import Path
+
+from alembic.config import Config
+
+ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"
+
+
+def dump_options() -> list[str]:
+    """Only the schemas taken over; ownership and privileges belong to each environment's roles.
+
+    pg_dump reads --schema as a pattern: the quotes keep each name exact, and --strict-names fails
+    when a schema is missing instead of leaving it out of the export.
+    """
+    schemas = (Config(str(ALEMBIC_INI)).get_main_option("takeover_schemas") or "").split()
+    if not schemas:
+        raise RuntimeError("alembic.ini must set takeover_schemas")
+    return [
+        "--schema-only",
+        "--no-owner",
+        "--no-privileges",
+        "--strict-names",
+        *('--schema="{}"'.format(schema.replace('"', '""')) for schema in schemas),
+    ]
+
+
+def dump_command(user: str, database: str) -> list[str]:
+    return ["pg_dump", *dump_options(), f"--username={user}", database]
+
+
+def schema(dump: str) -> list[str]:
+    """The statements of a dump, without its comments and the \\restrict lines of each run."""
+    return [
+        line
+        for line in dump.splitlines()
+        if line and not line.startswith(("--", "\\restrict ", "\\unrestrict "))
+    ]
+
+
+def main(arguments: list[str]) -> int:
+    if arguments == ["--options"]:
+        print(*dump_options())
+        return 0
+    expected, actual = (schema(Path(path).read_text()) for path in arguments)
+    difference = list(difflib.unified_diff(expected, actual, "expected", "actual", lineterm=""))
+    print("\n".join(difference))
+    return 1 if difference else 0
+
+
+if __name__ == "__main__":
+    raise SystemExit(main(sys.argv[1:]))
diff --git a/tests/runtime/test_migrations.py b/tests/runtime/test_migrations.py
index 0e0de2d..4918931 100644
--- a/tests/runtime/test_migrations.py
+++ b/tests/runtime/test_migrations.py
@@ -1,11 +1,101 @@
 import asyncio
+import re
+from pathlib import Path

+import pytest
 from alembic import command
+from alembic.config import Config
 from alembic.script import ScriptDirectory
-from sqlalchemy import text
+from fast_ddd_adapter.orm import Base
+from sqlalchemy import inspect, text
 from sqlalchemy.ext.asyncio import create_async_engine
+from testcontainers.community.postgres import PostgresContainer

 from tests.runtime.conftest import alembic_config
+from tests.runtime.schema_dump import dump_command, dump_options, main, schema
+
+# The legacy system this service took over. Replace these with its names and revisions.
+# The legacy head this service took over: service revisions round-trip down to it, never below.
+TAKEOVER_POINT = "legacy_0003"
+# The legacy system's rollback floor: legacy_0002 refuses to downgrade, so going past it fails.
+PAST_ROLLBACK_FLOOR = "legacy_0001"
+ROLLBACK_FLOOR_ERROR = RuntimeError
+ROLLBACK_FLOOR_GUARD = "legacy_0002 dropped ticket.legacy_flag and cannot be downgraded"
+ORIGINAL_SCHEMA = Path(__file__).with_name("legacy_schema.sql")
+LEGACY_TABLES = (
+    "ticket.ticket_type",
+    "ticket.ticket",
+    "ticket.ticket_tag",
+    "billing.charge",
+    "public.ticket_watcher",
+)
+LEGACY_ROWS = (
+    "INSERT INTO ticket.ticket_type (code, label) VALUES ('bug', 'Bug')",
+    "INSERT INTO ticket.ticket (id, type_code, amount) VALUES (1, 'bug', 10)",
+    "INSERT INTO ticket.ticket_tag (ticket_id, tag) VALUES (1, 'urgent')",
+    "INSERT INTO billing.charge (ticket_id, amount) VALUES (1, 10)",
+    "INSERT INTO public.ticket_watcher (watcher, ticket_id) VALUES ('alice', 1)",
+)
+LEGACY_ROW_QUERY = "SELECT to_jsonb(t) - 'note' FROM ticket.ticket t ORDER BY id"
+NOTE_COLUMN = (
+    "SELECT column_name FROM information_schema.columns"
+    " WHERE table_schema = 'ticket' AND table_name = 'ticket' AND column_name = 'note'"
+)
+
+
+async def fresh_database(database_url: str, name: str) -> str:
+    admin = create_async_engine(database_url, isolation_level="AUTOCOMMIT")
+    async with admin.connect() as connection:
+        await connection.execute(text(f"DROP DATABASE IF EXISTS {name}"))
+        await connection.execute(text(f"CREATE DATABASE {name}"))
+    await admin.dispose()
+    return database_url.rsplit("/", 1)[0] + f"/{name}"
+
+
+def database_schema(postgres: PostgresContainer, database_url: str) -> list[str]:
+    result = postgres.exec(dump_command(postgres.username, database_url.rsplit("/", 1)[1]))
+    assert result.exit_code == 0, result.output.decode()
+    return schema(result.output.decode())
+
+
+async def query(database_url: str, sql: str, **parameters: object) -> list[tuple[object, ...]]:
+    engine = create_async_engine(database_url)
+    try:
+        async with engine.begin() as connection:
+            result = await connection.execute(text(sql), parameters)
+            return [tuple(row) for row in result] if result.returns_rows else []
+    finally:
+        await engine.dispose()
+
+
+async def versions(database_url: str) -> set[object]:
+    config = alembic_config(database_url)
+    table = ".".join(
+        (
+            config.get_main_option("version_table_schema", ""),
+            config.get_main_option("version_table", ""),
+        )
+    )
+    return {version for (version,) in await query(database_url, f"SELECT * FROM {table}")}
+
+
+async def table_oids(database_url: str) -> list[tuple[object, ...]]:
+    return [
+        (table, *(await query(database_url, "SELECT to_regclass(:name)::oid", name=table))[0])
+        for table in LEGACY_TABLES
+    ]
+
+
+async def sequence_counters(database_url: str) -> list[tuple[object, ...]]:
+    return await query(
+        database_url, "SELECT schemaname, sequencename, last_value FROM pg_sequences ORDER BY 1, 2"
+    )
+
+
+def kernel_heads(config: Config) -> set[str]:
+    script = ScriptDirectory.from_config(config)
+    heads = [script.get_revision(head) for head in script.get_heads()]
+    return {head.revision for head in heads if head and "service" not in head.branch_labels}


 def test_each_branch_has_exactly_one_head(database_url: str) -> None:
@@ -23,15 +113,133 @@ async def test_models_have_no_pending_migration(database_url: str) -> None:
     await asyncio.to_thread(command.check, alembic_config(database_url))


-async def test_service_branch_downgrades_and_upgrades(database_url: str) -> None:
-    admin = create_async_engine(database_url, isolation_level="AUTOCOMMIT")
-    async with admin.connect() as connection:
-        await connection.execute(text("DROP DATABASE IF EXISTS migration_round_trip"))
-        await connection.execute(text("CREATE DATABASE migration_round_trip"))
-    await admin.dispose()
-    config = alembic_config(database_url.rsplit("/", 1)[0] + "/migration_round_trip")
+async def test_original_schema_comes_from_this_postgresql_major(database_url: str) -> None:
+    exported = re.search(
+        r"^-- Dumped from database version (\d+)\.", ORIGINAL_SCHEMA.read_text(), re.MULTILINE
+    )
+    [(server,)] = await query(database_url, "SHOW server_version")
+
+    assert exported
+    assert exported.group(1) == str(server).split(".")[0]
+
+
+async def test_primary_keys_follow_the_models(database_url: str) -> None:
+    tables = Base.metadata.sorted_tables
+    engine = create_async_engine(database_url)
+    async with engine.connect() as connection:
+        keys = await connection.run_sync(
+            lambda sync: {
+                table.key: inspect(sync).get_pk_constraint(table.name, table.schema)[
+                    "constrained_columns"
+                ]
+                for table in tables
+            }
+        )
+    await engine.dispose()
+
+    assert keys == {
+        table.key: [column.name for column in table.primary_key.columns] for table in tables
+    }
+
+
+async def test_checks_do_not_advance_sequences(
+    postgres: PostgresContainer, database_url: str
+) -> None:
+    before = await sequence_counters(database_url)
+
+    await asyncio.to_thread(command.check, alembic_config(database_url))
+    database_schema(postgres, database_url)
+
+    assert await sequence_counters(database_url) == before
+
+
+async def test_migrations_rebuild_the_original_schema(
+    postgres: PostgresContainer, database_url: str
+) -> None:
+    url = await fresh_database(database_url, "brownfield_rebuild")
+    await asyncio.to_thread(command.upgrade, alembic_config(url), TAKEOVER_POINT)
+
+    assert database_schema(postgres, url) == schema(ORIGINAL_SCHEMA.read_text())
+
+
+async def test_takeover_keeps_rows_and_tables(database_url: str) -> None:
+    url = await fresh_database(database_url, "brownfield_takeover")
+    config = alembic_config(url)
+    await asyncio.to_thread(command.upgrade, config, TAKEOVER_POINT)
+    for statement in LEGACY_ROWS:
+        await query(url, statement)
+    before = (await query(url, LEGACY_ROW_QUERY), await table_oids(url))

     await asyncio.to_thread(command.upgrade, config, "heads")
-    await asyncio.to_thread(command.downgrade, config, "service@base")
+
+    assert (await query(url, LEGACY_ROW_QUERY), await table_oids(url)) == before
+    assert await versions(url) == set(ScriptDirectory.from_config(config).get_heads())
+
+
+async def test_service_revisions_round_trip_above_the_takeover_point(
+    postgres: PostgresContainer, database_url: str
+) -> None:
+    url = await fresh_database(database_url, "brownfield_round_trip")
+    config = alembic_config(url)
+    await asyncio.to_thread(command.upgrade, config, "heads")
+    before = database_schema(postgres, url)
+
+    await asyncio.to_thread(command.downgrade, config, TAKEOVER_POINT)
+    assert await versions(url) == {TAKEOVER_POINT, *kernel_heads(config)}
+    assert await query(url, NOTE_COLUMN) == []
     await asyncio.to_thread(command.upgrade, config, "heads")
+
+    assert database_schema(postgres, url) == before
     await asyncio.to_thread(command.check, config)
+
+
+async def test_downgrade_past_the_rollback_floor_is_refused(
+    postgres: PostgresContainer, database_url: str
+) -> None:
+    url = await fresh_database(database_url, "brownfield_floor")
+    config = alembic_config(url)
+    await asyncio.to_thread(command.upgrade, config, "heads")
+    before = (await versions(url), database_schema(postgres, url))
+
+    with pytest.raises(ROLLBACK_FLOOR_ERROR, match=re.escape(ROLLBACK_FLOOR_GUARD)):
+        await asyncio.to_thread(command.downgrade, config, PAST_ROLLBACK_FLOOR)
+
+    assert (await versions(url), database_schema(postgres, url)) == before
+
+
+def test_dump_options_cover_only_the_schemas_taken_over() -> None:
+    schemas = alembic_config("").get_main_option("takeover_schemas", "").split()
+
+    assert schemas
+    assert [option for option in dump_options() if option.startswith("--schema=")] == [
+        f'--schema="{name}"' for name in schemas
+    ]
+    assert {"--schema-only", "--no-owner", "--no-privileges", "--strict-names"} <= set(
+        dump_options()
+    )
+
+
+def test_schema_drops_only_comments_and_restrict_lines() -> None:
+    dump = "--\n-- Name: t\n\\restrict abc\nCREATE TABLE t (id integer);\n\n\\unrestrict abc\n"
+
+    assert schema(dump) == ["CREATE TABLE t (id integer);"]
+
+
+def test_schema_dump_prints_the_statements_that_differ(
+    tmp_path: Path, capsys: pytest.CaptureFixture[str]
+) -> None:
+    expected, actual = tmp_path / "expected.sql", tmp_path / "actual.sql"
+    expected.write_text("\\restrict a\nCREATE TABLE t (id integer);\n")
+    actual.write_text("\\restrict b\nCREATE TABLE t (id bigint);\n")
+
+    assert main([str(expected), str(actual)]) == 1
+    assert capsys.readouterr().out.splitlines()[-2:] == [
+        "-CREATE TABLE t (id integer);",
+        "+CREATE TABLE t (id bigint);",
+    ]
+    assert main([str(expected), str(expected)]) == 0
+
+
+def test_schema_dump_prints_its_options(capsys: pytest.CaptureFixture[str]) -> None:
+    assert main(["--options"]) == 0
+    assert capsys.readouterr().out.split() == dump_options()
```

## Required tests

The patch's `tests/runtime/test_migrations.py` replaces the template's migration tests, which downgrade the whole service branch; in a taken-over service that would run the legacy downgrades. The new tests check:

- The kernel and service branches have one head each, and the models have no pending migration.
- The original export comes from the test server's PostgreSQL major version.
- Each model's primary key has the database's column order.
- The Alembic check and the schema dump leave every sequence's `last_value` unchanged.
- Migrating an empty database to the takeover point rebuilds the original schema export.
- Upgrading a database at the takeover point keeps its rows and table OIDs and writes the heads to the legacy version table.
- Service revisions downgrade to the takeover point, leaving only it and the kernel head, and upgrade again without changing the schema.
- A downgrade past the rollback floor fails with the legacy guard's message and leaves the version rows and the schema unchanged.
- The dump options name exactly the takeover schemas, quoted and with `--strict-names`, the schema filter drops only comments and pg_dump's `\restrict` lines, and the comparison command prints the statements that differ.

Before relying on them, break each boundary once: reverse a model's primary key, change a taken-over column's type or nullability or a Computed expression, change a legacy revision's key order or default, and change the major version in the export's header. Each change must fail a migration test.

## Pitfalls

- Keep `transaction_per_migration` at its default, False: a downgrade past the rollback floor then rolls back as one transaction and leaves the database as it was. `alembic/env.py` commits the statement it runs before `context.configure`; otherwise Alembic takes the open transaction as the caller's, ignores `transaction_per_migration` and refuses `autocommit_block()`. A legacy downgrade with non-transactional statements, such as `CREATE INDEX CONCURRENTLY`, cannot roll back that way.
- Never run `downgrade service@base` in a taken-over service: the `service` label covers the legacy revisions, so it targets the base of the legacy chain. With a rollback floor it stops at the floor's guard and leaves the database as it was only because the whole downgrade is one transaction; without one, it runs every legacy downgrade.
- The schema comparison covers everything `pg_dump --schema-only` prints for the takeover schemas except ownership and privileges, which belong to each environment's roles. Compare those per environment if the service relies on them.
- Put the service's new tables in the default schema or a takeover schema. A new schema is outside this recipe: `include_name` does not reflect it, so the check proposes its tables on every run, and adding it to `takeover_schemas` makes pg_dump's `--strict-names` fail at the takeover point, where it does not exist yet.
- Removing a model does not make autogenerate propose dropping its table: `include_name` skips every table that is not on `Base.metadata`. Write that revision by hand.

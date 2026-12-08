# Recipe for tables that keep a legacy identity

Placeholders: `<context>` is the bounded context, `<table>` the legacy table, `<entity>` the snake_case name the code gives one row, `<tenant_claim>` the JWT claim that names the tenant. The worked example uses `roster`, `roster_student_group`, `student_group` and `school_id`.

## When to use

- Use `references/workflows/aggregate.md` instead when the table can take the kernel's contract: a UUID primary key, a UUID organization column filled from the JWT organization claim, and `timestamptz` times. The kernel then filters tenants, versions rows, generates `not_found`/`already_exists` and records domain events. Converting the data once (a data migration) and adopting that contract costs less than maintaining this mapping.
- Use this recipe for a table whose identity must stay as the legacy system wrote it, because other systems read the same rows or the API keeps its existing ids. The service writes its own domain dataclasses, repository and ORM model for the table and still uses `execute()` from `fast_ddd_adapter.controller` for the transaction and the kernel's JWT verification. The unit is the table: the rest of a context can use the aggregate workflow.
- When the table already exists in a production database, take its schema over first with `references/recipes/brownfield-migration.md`. Its takeover steps and pg_dump comparison are the schema verification for this recipe; the model then declares the table exactly as the comparison shows it.

Use it only when all three premises hold; if one does not, the recipe does not apply. Then either convert the data once and use `references/workflows/aggregate.md`, or ask the user how the service should model the table before writing code.

1. **The tenant is one string claim in the JWT.** Every request names its tenant in a single claim of the token the kernel already verifies, and the table stores that value in one column. Check: decode a production token and compare the claim with the column's values and length; a tenant taken from the path, a header or a cookie session, or a tenant made of several levels, does not qualify.
2. **The ids are strings that are safe in a URL path.** The primary key is one string column or a fixed ordered set of them (a composite key), and every stored value matches one character pattern, such as `^[A-Za-z0-9][A-Za-z0-9._~-]{0,35}$`, whose length fits the column. Check: `SELECT count(*) FROM <table> WHERE <column> !~ '<pattern>'` returns 0 for each key column and the tenant column; a value with `/` or a space, or one made only of dots, needs another path design.
3. **Each time column holds integer epoch time in one unit.** The column is `INTEGER` or `BIGINT`, every value is in the same unit (seconds in the worked example), and `NULL` means the same thing for every row. Check: compare `min` and `max` of each column with the dates the legacy system was in use; values about 1000 times larger are milliseconds.

What the service gives up for this table, and what it does instead:

- Tenant filtering: the kernel does not filter a table without `RepositoryBase`. Every repository method takes the tenant and adds it to every statement; a statement without it reads or changes another tenant's rows. The repository tests prove each method rejects another tenant.
- Versions and `ETag`: PATCH and DELETE are last-writer-wins. When the legacy table has a version column, keep it and update with `WHERE version = :expected`.
- Domain events, integration messages, archive snapshots and operation history: none are recorded for this table, and `references/recipes/archive-snapshot.md`, `references/recipes/operation-history.md` and `references/recipes/batch-operations.md` do not apply to it.
- Generated error codes: the service declares its own `<context>.<entity>.not_found` and `<context>.<entity>.already_exists` `DomainError` subclasses and registers the primary key itself.
- A request that also uses kernel aggregates still needs the UUID organization claim; this recipe adds its own claim beside it.

Conversion rules, for every value the service reads or writes:

- Lossless: what the service writes reads back unchanged, and the API returns the stored value, never a reformatted one. Before converting a column to a kernel type later, prove every row survives the conversion, for example `str(UUID(value)) == value`.
- Clock: the database decides the creation time, with the transaction start time `floor(extract(epoch FROM now()))::bigint` (`epoch_seconds()` in the worked example). `extract` returns a fraction, so `floor` keeps whole seconds.
- Unit: the domain, the database and the API all carry the same integer unit; the API rejects strings, floats and values outside 0 to the column's maximum with 422.
- `NULL`: kept as `None` in the domain and `null` in the API, never replaced with 0.
- Authorization still comes only from the JWT: the tenant is read from the verified token, never from the path, query or body, and another tenant's row is a 404, not a 403.

## Rules that still apply

The kernel rules assume `AggregateRoot` and `RepositoryBase`. For this table only the sections and bullets listed here apply, with the exceptions named. Everything else in `references/rules/` and `references/decisions.md`, `references/workflows/aggregate.md`, `references/workflows/domain-command.md`, `references/workflows/batch-operation.md` and `references/workflows/event-handler.md` does not apply to it; this recipe states the tenant rules and the required tests itself.

| Rule file | Section or bullet | Exceptions for this table |
|---|---|---|
| `references/rules/layering.md` | Dependency rules | none |
| `references/rules/layering.md` | Shared code | none |
| `references/rules/layering.md` | Layers: the Port bullet and the composition-root paragraph | Domain, use case, controller and repository follow this recipe's files instead of `AggregateRoot` and `RepositoryBase`. |
| `references/rules/api.md` | Status codes | The `403` row also covers a token without `<tenant_claim>`. In the `404` row a malformed id is 422 here, because path ids are validated with a pattern instead of matched by a convertor; an empty segment or `/` still matches no route. The ordering bullet gains a step: a malformed `<tenant_claim>` returns 401 after routing, 400 and `require()`, not in the middleware. |
| `references/rules/api.md` | Error codes | The kernel generates no `not_found` or `already_exists` here: declare both. The primary key does not register itself: map the database's own constraint name with `register_constraint_error()` from `fast_ddd_adapter.db_errors`. |
| `references/rules/api.md` | Naming | none |
| `references/rules/api.md` | Routing: the list query bullet and the response model bullet | Ids are path segments matching the recipe's pattern, not `{xxx_id:uuid}`; responses carry no `etag`. |
| `references/rules/security.md` | Authentication and authorization | The "User and organization come only from the token" bullet applies to `<tenant_claim>`: the service reads it from `current_principal()` in `fast_ddd_port.auth`. Tests sign their own tokens, because `TokenFactory` signs only a UUID organization claim. |
| `references/rules/security.md` | Tenant isolation: the "Bound resource use" bullet | none |
| `references/rules/time-and-serialization.md` | Serialization | The "Value types on the wire" bullet does not apply to the time columns: they travel as integers, never through `Timestamp`. |
| `references/rules/testing.md` | Test infrastructure | Build `tests/conftest.py`, `tests/port/conftest.py` and `tests/support.py` from the worked example; a table without events or outbound clients needs no `infrastructure` fixture, and a service whose aggregates already have one keeps it. Adapter tests open `unit_of_work_scope()` with `organization_id=None`; API tests sign tokens with the service's own key instead of `TokenFactory`. |

## Files to change

The worked example adds a `roster` context with one table, `roster_student_group`, keyed by `school_id`, `term_code` and `group_code`:

- `app/core/<context>/domain/<entity>.py`: the key and row dataclasses (`@dataclass(frozen=True, slots=True)`) with string ids, a tenant `NewType` over `str`, integer times and the row's invariants.
- `app/core/<context>/domain/errors.py` and `repository.py`: the `DomainError` subclasses and the repository Protocol; every method takes the tenant.
- `app/core/<context>/use_case/<entity>_use_case.py`: a use case class that receives the Protocol.
- `app/adapter/repository/<context>/<entity>_model.py` and `<entity>_repository.py`: the ORM model on `Base` from `fast_ddd_adapter.orm` with the database's key order, and the repository that names the tenant in every statement and registers the primary key.
- `app/adapter/controller/<context>/`: the controller, which wraps each call in `execute()`, and the PATCH command.
- `app/port/restful/<context>/`: the tenant dependency, the schemas and the router.
- `app/adapter/repository/models.py`, `app/wiring.py` and one service revision in `alembic/versions/` (omit the revision when the brownfield recipe took the table over).
- `tests/conftest.py`, `tests/support.py`, `tests/core/`, `tests/adapter/`, `tests/port/` and `tests/test_error_catalog.py`.

## Steps

1. Check the three premises against the production data and tokens. Write down the tenant claim, the id pattern and length, the key order and the time unit.
2. For an existing table, apply `references/recipes/brownfield-migration.md` first so the service owns the table's schema. For a new table, write a service revision.
3. From the root of the service, save the diff in the worked example below and run `git apply --check <file>`. It succeeds only on a freshly generated service whose service branch starts at the template baseline `service_0000`; then run `git apply <file>`. In any other service, for example one with aggregates, another recipe's patch or the package markers the bounded-context workflow created, it lists each file that already exists or does not match. Apply the rest with `git apply --exclude=<path> <file>` (one `--exclude` per listed path) and merge each listed file by hand; an existing empty package marker needs nothing. Then point the revision's `down_revision` at the current service head, or omit the revision when the brownfield takeover brought the table (a service generated with `initialize_service_baseline=false` has no `service_0000`), add the table to the existing truncate list, and rename the test helpers (`tokens`, `client`, `ALL_PERMISSIONS`, `JWT_SETTINGS`) that collide with existing ones.
4. Rename `roster`, `student_group`, `school_id` and the columns to the legacy names. Keep the model's `PrimaryKeyConstraint` in the database's column order and the constraint name the database has.
5. Set the kernel's `organization_id_claim` to the UUID organization claim, never to `<tenant_claim>`: the kernel parses that claim as a UUID and rejects every token whose value is not one.
6. Grant the permissions `<entity>:read`, `<entity>:create`, `<entity>:update` and `<entity>:delete` in the identity provider, then run `make check`.

## Worked example

```diff
diff --git a/alembic/versions/2026_12_08_0000-7c4e2a9d1b35_create_roster_student_group.py b/alembic/versions/2026_12_08_0000-7c4e2a9d1b35_create_roster_student_group.py
new file mode 100644
index 0000000..7060743
--- /dev/null
+++ b/alembic/versions/2026_12_08_0000-7c4e2a9d1b35_create_roster_student_group.py
@@ -0,0 +1,35 @@
+"""create roster student group
+
+Revision ID: 7c4e2a9d1b35
+Revises: service_0000
+Create Date: 2026-12-08 00:00:00
+"""
+
+from collections.abc import Sequence
+
+import sqlalchemy as sa
+from alembic import op
+
+revision: str = "7c4e2a9d1b35"
+down_revision: str | Sequence[str] | None = "service_0000"
+branch_labels: str | Sequence[str] | None = None
+depends_on: str | Sequence[str] | None = None
+
+
+def upgrade() -> None:
+    op.create_table(
+        "roster_student_group",
+        sa.Column("school_id", sa.String(length=36), nullable=False),
+        sa.Column("term_code", sa.String(length=36), nullable=False),
+        sa.Column("group_code", sa.String(length=36), nullable=False),
+        sa.Column("name", sa.String(length=200), nullable=False),
+        sa.Column("created_at", sa.BigInteger(), nullable=False),
+        sa.Column("closed_at", sa.BigInteger(), nullable=True),
+        sa.PrimaryKeyConstraint(
+            "school_id", "term_code", "group_code", name=op.f("pk_roster_student_group")
+        ),
+    )
+
+
+def downgrade() -> None:
+    op.drop_table("roster_student_group")
diff --git a/app/adapter/controller/__init__.py b/app/adapter/controller/__init__.py
new file mode 100644
index 0000000..e69de29
diff --git a/app/adapter/controller/roster/__init__.py b/app/adapter/controller/roster/__init__.py
new file mode 100644
index 0000000..e69de29
diff --git a/app/adapter/controller/roster/student_group_commands.py b/app/adapter/controller/roster/student_group_commands.py
new file mode 100644
index 0000000..77c3785
--- /dev/null
+++ b/app/adapter/controller/roster/student_group_commands.py
@@ -0,0 +1,14 @@
+from dataclasses import dataclass
+
+from fast_ddd_adapter.commands import UNSET, Unset
+
+from app.core.roster.domain.student_group import StudentGroupKey
+
+
+@dataclass(frozen=True, slots=True)
+class UpdateStudentGroupCommand:
+    """PATCH: ``UNSET`` keeps the current value; ``closed_at=None`` reopens the group."""
+
+    key: StudentGroupKey
+    name: str | Unset = UNSET
+    closed_at: int | Unset | None = UNSET
diff --git a/app/adapter/controller/roster/student_group_controller.py b/app/adapter/controller/roster/student_group_controller.py
new file mode 100644
index 0000000..3aa8501
--- /dev/null
+++ b/app/adapter/controller/roster/student_group_controller.py
@@ -0,0 +1,43 @@
+from fast_ddd_adapter.commands import merge
+from fast_ddd_adapter.controller import execute
+
+from app.adapter.controller.roster.student_group_commands import UpdateStudentGroupCommand
+from app.adapter.repository.roster.student_group_repository import StudentGroupRepository
+from app.core.roster.domain.student_group import (
+    SchoolId,
+    StudentGroup,
+    StudentGroupKey,
+    StudentGroupPage,
+)
+from app.core.roster.use_case.student_group_use_case import StudentGroupUseCase
+
+
+class StudentGroupController:
+    """The school comes from the caller, never from the kernel's organization context."""
+
+    def __init__(self) -> None:
+        self._repository = StudentGroupRepository()
+        self._use_case = StudentGroupUseCase(self._repository)
+
+    async def list(self, school_id: SchoolId, *, offset: int, limit: int) -> StudentGroupPage:
+        return await execute(lambda: self._repository.list(school_id, offset=offset, limit=limit))
+
+    async def get(self, school_id: SchoolId, key: StudentGroupKey) -> StudentGroup:
+        return await execute(lambda: self._repository.get(school_id, key, lock=False))
+
+    async def create(self, school_id: SchoolId, key: StudentGroupKey, name: str) -> StudentGroup:
+        return await execute(lambda: self._use_case.create(school_id, key, name))
+
+    async def update(self, school_id: SchoolId, command: UpdateStudentGroupCommand) -> StudentGroup:
+        async def update() -> StudentGroup:
+            group = await self._repository.get(school_id, command.key, lock=True)
+            return await self._use_case.change(
+                group,
+                name=merge(command.name, group.name),
+                closed_at=merge(command.closed_at, group.closed_at),
+            )
+
+        return await execute(update)
+
+    async def delete(self, school_id: SchoolId, key: StudentGroupKey) -> None:
+        await execute(lambda: self._use_case.delete(school_id, key))
diff --git a/app/adapter/repository/models.py b/app/adapter/repository/models.py
index e69de29..dcb5f67 100644
--- a/app/adapter/repository/models.py
+++ b/app/adapter/repository/models.py
@@ -0,0 +1,5 @@
+"""Every ORM model module; Alembic's env.py imports this so all tables reach Base.metadata."""
+
+from app.adapter.repository.roster import student_group_model
+
+MODEL_MODULES = (student_group_model,)
diff --git a/app/adapter/repository/roster/__init__.py b/app/adapter/repository/roster/__init__.py
new file mode 100644
index 0000000..e69de29
diff --git a/app/adapter/repository/roster/student_group_model.py b/app/adapter/repository/roster/student_group_model.py
new file mode 100644
index 0000000..15293d3
--- /dev/null
+++ b/app/adapter/repository/roster/student_group_model.py
@@ -0,0 +1,17 @@
+from fast_ddd_adapter.orm import Base
+from sqlalchemy import BigInteger, PrimaryKeyConstraint, String
+from sqlalchemy.orm import Mapped, mapped_column
+
+
+class StudentGroupModel(Base):
+    """The legacy table as it is: the key order and column types come from the database."""
+
+    __tablename__ = "roster_student_group"
+    __table_args__ = (PrimaryKeyConstraint("school_id", "term_code", "group_code"),)
+
+    school_id: Mapped[str] = mapped_column(String(36))
+    term_code: Mapped[str] = mapped_column(String(36))
+    group_code: Mapped[str] = mapped_column(String(36))
+    name: Mapped[str] = mapped_column(String(200))
+    created_at: Mapped[int] = mapped_column(BigInteger)
+    closed_at: Mapped[int | None] = mapped_column(BigInteger)
diff --git a/app/adapter/repository/roster/student_group_repository.py b/app/adapter/repository/roster/student_group_repository.py
new file mode 100644
index 0000000..bb979ba
--- /dev/null
+++ b/app/adapter/repository/roster/student_group_repository.py
@@ -0,0 +1,128 @@
+from datetime import datetime
+
+from fast_ddd_adapter.db_errors import register_constraint_error
+from fast_ddd_adapter.session import current_session_provider
+from sqlalchemy import (
+    BigInteger,
+    ColumnElement,
+    cast,
+    delete,
+    extract,
+    func,
+    insert,
+    select,
+    update,
+)
+from sqlalchemy.ext.asyncio import AsyncSession
+
+from app.adapter.repository.roster.student_group_model import StudentGroupModel
+from app.core.roster.domain.errors import StudentGroupAlreadyExists, StudentGroupNotFound
+from app.core.roster.domain.student_group import (
+    SchoolId,
+    StudentGroup,
+    StudentGroupKey,
+    StudentGroupPage,
+)
+
+# Takes over a database's own primary key name; use the name the legacy table has.
+register_constraint_error("pk_roster_student_group", StudentGroupAlreadyExists)
+
+
+def epoch_seconds(moment: ColumnElement[datetime]) -> ColumnElement[int]:
+    """Whole Unix seconds, rounded down as the legacy system wrote them."""
+    return cast(func.floor(extract("epoch", moment)), BigInteger)
+
+
+# The transaction's start time.
+DATABASE_NOW = epoch_seconds(func.now())
+
+
+def _in_school(school_id: SchoolId) -> ColumnElement[bool]:
+    """The only tenant condition: every statement on this table goes through it."""
+    return StudentGroupModel.school_id == school_id
+
+
+def _matches(school_id: SchoolId, key: StudentGroupKey) -> tuple[ColumnElement[bool], ...]:
+    return (
+        _in_school(school_id),
+        StudentGroupModel.term_code == key.term_code,
+        StudentGroupModel.group_code == key.group_code,
+    )
+
+
+def _to_domain(row: StudentGroupModel) -> StudentGroup:
+    return StudentGroup(
+        school_id=SchoolId(row.school_id),
+        key=StudentGroupKey(term_code=row.term_code, group_code=row.group_code),
+        name=row.name,
+        created_at=row.created_at,
+        closed_at=row.closed_at,
+    )
+
+
+class StudentGroupRepository:
+    """Every statement names the school: this table has no kernel tenant filter."""
+
+    @property
+    def _session(self) -> AsyncSession:
+        return current_session_provider().session
+
+    async def list(self, school_id: SchoolId, *, offset: int, limit: int) -> StudentGroupPage:
+        in_school = _in_school(school_id)
+        total = await self._session.scalar(
+            select(func.count()).select_from(StudentGroupModel).where(in_school)
+        )
+        rows = await self._session.scalars(
+            select(StudentGroupModel)
+            .where(in_school)
+            .order_by(StudentGroupModel.term_code, StudentGroupModel.group_code)
+            .offset(offset)
+            .limit(limit)
+        )
+        return StudentGroupPage(total=total or 0, items=[_to_domain(row) for row in rows])
+
+    async def get(self, school_id: SchoolId, key: StudentGroupKey, *, lock: bool) -> StudentGroup:
+        statement = select(StudentGroupModel).where(*_matches(school_id, key))
+        if lock:
+            statement = statement.with_for_update()
+        row = await self._session.scalar(statement)
+        if row is None:
+            raise StudentGroupNotFound(term_code=key.term_code, group_code=key.group_code)
+        return _to_domain(row)
+
+    async def add(self, school_id: SchoolId, key: StudentGroupKey, name: str) -> StudentGroup:
+        inserted = await self._session.execute(
+            insert(StudentGroupModel)
+            .values(
+                school_id=school_id,
+                term_code=key.term_code,
+                group_code=key.group_code,
+                name=name,
+                created_at=DATABASE_NOW,
+                closed_at=None,
+            )
+            .returning(StudentGroupModel.created_at)
+        )
+        return StudentGroup(
+            school_id=school_id,
+            key=key,
+            name=name,
+            created_at=inserted.scalar_one(),
+            closed_at=None,
+        )
+
+    async def update(self, group: StudentGroup) -> None:
+        await self._session.execute(
+            update(StudentGroupModel)
+            .where(*_matches(group.school_id, group.key))
+            .values(name=group.name, closed_at=group.closed_at)
+        )
+
+    async def delete(self, school_id: SchoolId, key: StudentGroupKey) -> None:
+        deleted = await self._session.scalar(
+            delete(StudentGroupModel)
+            .where(*_matches(school_id, key))
+            .returning(StudentGroupModel.term_code)
+        )
+        if deleted is None:
+            raise StudentGroupNotFound(term_code=key.term_code, group_code=key.group_code)
diff --git a/app/core/roster/__init__.py b/app/core/roster/__init__.py
new file mode 100644
index 0000000..e69de29
diff --git a/app/core/roster/domain/__init__.py b/app/core/roster/domain/__init__.py
new file mode 100644
index 0000000..e69de29
diff --git a/app/core/roster/domain/errors.py b/app/core/roster/domain/errors.py
new file mode 100644
index 0000000..9a17286
--- /dev/null
+++ b/app/core/roster/domain/errors.py
@@ -0,0 +1,33 @@
+from dataclasses import dataclass
+from typing import ClassVar
+
+from fast_ddd.errors import DomainError, ErrorKind
+
+
+@dataclass
+class StudentGroupNotFound(DomainError):
+    """Also raised for another school's group, so its existence does not leak."""
+
+    code: ClassVar[str] = "roster.student_group.not_found"
+    kind: ClassVar[ErrorKind] = ErrorKind.NOT_FOUND
+    message: ClassVar[str] = "Student group {termCode}/{groupCode} was not found"
+
+    term_code: str
+    group_code: str
+
+
+@dataclass
+class StudentGroupAlreadyExists(DomainError):
+    code: ClassVar[str] = "roster.student_group.already_exists"
+    kind: ClassVar[ErrorKind] = ErrorKind.ALREADY_EXISTS
+    message: ClassVar[str] = "A student group with this term and group code already exists"
+
+
+@dataclass
+class StudentGroupClosedBeforeCreated(DomainError):
+    code: ClassVar[str] = "roster.student_group.closed_before_created"
+    kind: ClassVar[ErrorKind] = ErrorKind.INVALID
+    message: ClassVar[str] = "closedAt {closedAt} is earlier than createdAt {createdAt}"
+
+    closed_at: int
+    created_at: int
diff --git a/app/core/roster/domain/repository.py b/app/core/roster/domain/repository.py
new file mode 100644
index 0000000..ef9c4af
--- /dev/null
+++ b/app/core/roster/domain/repository.py
@@ -0,0 +1,28 @@
+from typing import Protocol
+
+from app.core.roster.domain.student_group import (
+    SchoolId,
+    StudentGroup,
+    StudentGroupKey,
+    StudentGroupPage,
+)
+
+
+class StudentGroupRepositoryInterface(Protocol):
+    """Every method takes the school: no kernel tenant filter applies to this table."""
+
+    async def list(self, school_id: SchoolId, *, offset: int, limit: int) -> StudentGroupPage: ...
+
+    async def get(self, school_id: SchoolId, key: StudentGroupKey, *, lock: bool) -> StudentGroup:
+        """Raises ``StudentGroupNotFound`` when the school has no such group."""
+        ...
+
+    async def add(self, school_id: SchoolId, key: StudentGroupKey, name: str) -> StudentGroup:
+        """Inserts with ``created_at`` from the database clock."""
+        ...
+
+    async def update(self, group: StudentGroup) -> None: ...
+
+    async def delete(self, school_id: SchoolId, key: StudentGroupKey) -> None:
+        """Raises ``StudentGroupNotFound`` when the school has no such group."""
+        ...
diff --git a/app/core/roster/domain/student_group.py b/app/core/roster/domain/student_group.py
new file mode 100644
index 0000000..57cb9f4
--- /dev/null
+++ b/app/core/roster/domain/student_group.py
@@ -0,0 +1,38 @@
+"""A legacy table kept as it is: string keys, a string tenant and epoch-second times."""
+
+from dataclasses import dataclass, replace
+from typing import NewType
+
+from app.core.roster.domain.errors import StudentGroupClosedBeforeCreated
+
+SchoolId = NewType("SchoolId", str)
+
+
+@dataclass(frozen=True, slots=True)
+class StudentGroupKey:
+    """The primary key within a school, in the database's column order."""
+
+    term_code: str
+    group_code: str
+
+
+@dataclass(frozen=True, slots=True)
+class StudentGroup:
+    """``created_at`` and ``closed_at`` are Unix epoch seconds, as the database stores them."""
+
+    school_id: SchoolId
+    key: StudentGroupKey
+    name: str
+    created_at: int
+    closed_at: int | None
+
+    def change(self, *, name: str, closed_at: int | None) -> "StudentGroup":
+        if closed_at is not None and closed_at < self.created_at:
+            raise StudentGroupClosedBeforeCreated(closed_at=closed_at, created_at=self.created_at)
+        return replace(self, name=name, closed_at=closed_at)
+
+
+@dataclass(frozen=True, slots=True)
+class StudentGroupPage:
+    total: int
+    items: list[StudentGroup]
diff --git a/app/core/roster/use_case/__init__.py b/app/core/roster/use_case/__init__.py
new file mode 100644
index 0000000..e69de29
diff --git a/app/core/roster/use_case/student_group_use_case.py b/app/core/roster/use_case/student_group_use_case.py
new file mode 100644
index 0000000..27a3e4e
--- /dev/null
+++ b/app/core/roster/use_case/student_group_use_case.py
@@ -0,0 +1,20 @@
+from app.core.roster.domain.repository import StudentGroupRepositoryInterface
+from app.core.roster.domain.student_group import SchoolId, StudentGroup, StudentGroupKey
+
+
+class StudentGroupUseCase:
+    def __init__(self, repository: StudentGroupRepositoryInterface) -> None:
+        self._repository = repository
+
+    async def create(self, school_id: SchoolId, key: StudentGroupKey, name: str) -> StudentGroup:
+        return await self._repository.add(school_id, key, name)
+
+    async def change(
+        self, group: StudentGroup, *, name: str, closed_at: int | None
+    ) -> StudentGroup:
+        changed = group.change(name=name, closed_at=closed_at)
+        await self._repository.update(changed)
+        return changed
+
+    async def delete(self, school_id: SchoolId, key: StudentGroupKey) -> None:
+        await self._repository.delete(school_id, key)
diff --git a/app/port/restful/__init__.py b/app/port/restful/__init__.py
new file mode 100644
index 0000000..e69de29
diff --git a/app/port/restful/roster/__init__.py b/app/port/restful/roster/__init__.py
new file mode 100644
index 0000000..e69de29
diff --git a/app/port/restful/roster/legacy_tenant.py b/app/port/restful/roster/legacy_tenant.py
new file mode 100644
index 0000000..21bb410
--- /dev/null
+++ b/app/port/restful/roster/legacy_tenant.py
@@ -0,0 +1,33 @@
+"""The school a request acts for, from the legacy identity provider's string claim.
+
+The kernel's ``organization_id_claim`` must not name this claim: the kernel parses that claim
+as a UUID and rejects the token otherwise.
+"""
+
+import re
+from typing import Annotated
+
+from fast_ddd_port.auth import current_principal
+from fast_ddd_port.problems import HttpProblem
+from fastapi import Depends
+
+from app.core.roster.domain.student_group import SchoolId
+
+SCHOOL_ID_CLAIM = "school_id"
+# A letter or digit first: an id made of dots is a path dot segment that clients remove.
+LEGACY_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._~-]{0,35}$"
+_LEGACY_ID = re.compile(LEGACY_ID_PATTERN)
+
+
+def current_school_id() -> SchoolId:
+    claim = current_principal().claims.get(SCHOOL_ID_CLAIM)
+    if claim is None:
+        raise HttpProblem("auth.permission_denied", detail="the token names no school")
+    if not isinstance(claim, str) or not _LEGACY_ID.fullmatch(claim):
+        raise HttpProblem(
+            "auth.token_invalid", headers={"WWW-Authenticate": 'Bearer error="invalid_token"'}
+        )
+    return SchoolId(claim)
+
+
+type CurrentSchool = Annotated[SchoolId, Depends(current_school_id)]
diff --git a/app/port/restful/roster/student_group_router.py b/app/port/restful/roster/student_group_router.py
new file mode 100644
index 0000000..5eef20d
--- /dev/null
+++ b/app/port/restful/roster/student_group_router.py
@@ -0,0 +1,70 @@
+from typing import Annotated
+
+from fast_ddd_port.auth import require
+from fast_ddd_port.http import PageResponse
+from fastapi import APIRouter, Path, Query, Response, status
+
+from app.adapter.controller.roster.student_group_controller import StudentGroupController
+from app.core.roster.domain.student_group import StudentGroupKey
+from app.port.restful.roster.legacy_tenant import LEGACY_ID_PATTERN, CurrentSchool
+from app.port.restful.roster.student_group_schemas import (
+    CreateStudentGroupRequest,
+    StudentGroupListQuery,
+    StudentGroupResponse,
+    UpdateStudentGroupRequest,
+)
+
+router = APIRouter(prefix="/student-groups", tags=["student-groups"])
+controller = StudentGroupController()
+
+type PathId = Annotated[str, Path(pattern=LEGACY_ID_PATTERN)]
+ITEM = "/{term_code}/{group_code}"
+
+
+@router.get("", dependencies=[require("student_group:read")])
+async def list_student_groups(
+    school_id: CurrentSchool, query: Annotated[StudentGroupListQuery, Query()]
+) -> PageResponse[StudentGroupResponse]:
+    page = await controller.list(school_id, offset=query.offset, limit=query.limit)
+    return PageResponse(
+        total=page.total, items=[StudentGroupResponse.from_domain(g) for g in page.items]
+    )
+
+
+@router.get(ITEM, dependencies=[require("student_group:read")])
+async def get_student_group(
+    term_code: PathId, group_code: PathId, school_id: CurrentSchool
+) -> StudentGroupResponse:
+    group = await controller.get(school_id, StudentGroupKey(term_code, group_code))
+    return StudentGroupResponse.from_domain(group)
+
+
+@router.post(
+    "", status_code=status.HTTP_201_CREATED, dependencies=[require("student_group:create")]
+)
+async def create_student_group(
+    body: CreateStudentGroupRequest, school_id: CurrentSchool, response: Response
+) -> StudentGroupResponse:
+    group = await controller.create(school_id, body.key(), body.name)
+    response.headers["Location"] = f"{router.prefix}/{body.term_code}/{body.group_code}"
+    return StudentGroupResponse.from_domain(group)
+
+
+@router.patch(ITEM, dependencies=[require("student_group:update")])
+async def update_student_group(
+    term_code: PathId,
+    group_code: PathId,
+    body: UpdateStudentGroupRequest,
+    school_id: CurrentSchool,
+) -> StudentGroupResponse:
+    command = body.to_command(StudentGroupKey(term_code, group_code))
+    return StudentGroupResponse.from_domain(await controller.update(school_id, command))
+
+
+@router.delete(
+    ITEM, status_code=status.HTTP_204_NO_CONTENT, dependencies=[require("student_group:delete")]
+)
+async def delete_student_group(
+    term_code: PathId, group_code: PathId, school_id: CurrentSchool
+) -> None:
+    await controller.delete(school_id, StudentGroupKey(term_code, group_code))
diff --git a/app/port/restful/roster/student_group_schemas.py b/app/port/restful/roster/student_group_schemas.py
new file mode 100644
index 0000000..513d096
--- /dev/null
+++ b/app/port/restful/roster/student_group_schemas.py
@@ -0,0 +1,58 @@
+from typing import Annotated
+
+from fast_ddd_port.http import MAX_BATCH_ITEMS
+from fast_ddd_port.models import RequestModel, ResponseModel, unset_if_missing
+from pydantic import MISSING, Field, StrictInt
+
+from app.adapter.controller.roster.student_group_commands import UpdateStudentGroupCommand
+from app.core.roster.domain.student_group import StudentGroup, StudentGroupKey
+from app.port.restful.roster.legacy_tenant import LEGACY_ID_PATTERN
+
+BIGINT_MAX = 2**63 - 1
+
+type LegacyId = Annotated[str, Field(pattern=LEGACY_ID_PATTERN)]
+type Name = Annotated[str, Field(min_length=1, max_length=200)]
+# Integer seconds on the wire, as the legacy API sent them; strings and floats are rejected.
+type EpochSeconds = Annotated[StrictInt, Field(ge=0, le=BIGINT_MAX)]
+
+
+class CreateStudentGroupRequest(RequestModel):
+    term_code: LegacyId
+    group_code: LegacyId
+    name: Name
+
+    def key(self) -> StudentGroupKey:
+        return StudentGroupKey(term_code=self.term_code, group_code=self.group_code)
+
+
+class UpdateStudentGroupRequest(RequestModel):
+    name: Name | MISSING = MISSING
+    closed_at: EpochSeconds | MISSING | None = MISSING
+
+    def to_command(self, key: StudentGroupKey) -> UpdateStudentGroupCommand:
+        return UpdateStudentGroupCommand(
+            key=key, name=unset_if_missing(self.name), closed_at=unset_if_missing(self.closed_at)
+        )
+
+
+class StudentGroupListQuery(RequestModel):
+    offset: Annotated[int, Field(ge=0, le=10_000)] = 0
+    limit: Annotated[int, Field(ge=1, le=MAX_BATCH_ITEMS)] = 20
+
+
+class StudentGroupResponse(ResponseModel):
+    term_code: str
+    group_code: str
+    name: str
+    created_at: int
+    closed_at: int | None
+
+    @classmethod
+    def from_domain(cls, group: StudentGroup) -> "StudentGroupResponse":
+        return cls(
+            term_code=group.key.term_code,
+            group_code=group.key.group_code,
+            name=group.name,
+            created_at=group.created_at,
+            closed_at=group.closed_at,
+        )
diff --git a/app/wiring.py b/app/wiring.py
index 552c903..221a514 100644
--- a/app/wiring.py
+++ b/app/wiring.py
@@ -6,6 +6,7 @@ from fastapi import FastAPI
 from faststream.rabbit import RabbitBroker
 from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

+from app.port.restful.roster import student_group_router
 from app.settings import Settings

 type Closer = Callable[[], Awaitable[None]]
@@ -19,8 +20,8 @@ def wire_events(_bus: EventBus) -> None:
     pass


-def wire_http(_app: FastAPI) -> None:
-    pass
+def wire_http(app: FastAPI) -> None:
+    app.include_router(student_group_router.router)


 def wire_consumer(
diff --git a/tests/adapter/__init__.py b/tests/adapter/__init__.py
new file mode 100644
index 0000000..e69de29
diff --git a/tests/adapter/test_student_group_repository.py b/tests/adapter/test_student_group_repository.py
new file mode 100644
index 0000000..1e7e425
--- /dev/null
+++ b/tests/adapter/test_student_group_repository.py
@@ -0,0 +1,158 @@
+from collections.abc import Awaitable, Callable
+from datetime import UTC, datetime
+from typing import Any
+
+import pytest
+from fast_ddd.context import User
+from fast_ddd_adapter.controller import execute
+from fast_ddd_adapter.session import current_session_provider
+from fast_ddd_adapter.testing import unit_of_work_scope
+from sqlalchemy import DateTime, func, inspect, literal, select, text
+from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
+
+from app.adapter.repository.roster.student_group_model import StudentGroupModel
+from app.adapter.repository.roster.student_group_repository import (
+    StudentGroupRepository,
+    epoch_seconds,
+)
+from app.core.roster.domain.errors import StudentGroupAlreadyExists, StudentGroupNotFound
+from app.core.roster.domain.student_group import SchoolId, StudentGroupKey
+
+type Factory = async_sessionmaker[AsyncSession]
+
+SCHOOL = SchoolId("SCH-A")
+OTHER_SCHOOL = SchoolId("SCH-B")
+# Valid legacy ids that are not UUIDs, in both key columns.
+KEY = StudentGroupKey(term_code="2026-fall", group_code="G.01")
+repository = StudentGroupRepository()
+
+
+async def unit_of_work[T](factory: Factory, work: Callable[[], Awaitable[T]]) -> T:
+    """No kernel organization: this table is scoped by the school the caller passes."""
+    with unit_of_work_scope(factory, user=User(id="user-1"), organization_id=None):
+        return await execute(work)
+
+
+async def stored_rows(engine: AsyncEngine) -> list[tuple[Any, ...]]:
+    async with engine.connect() as connection:
+        result = await connection.execute(
+            text(
+                "SELECT school_id, term_code, group_code, name, created_at, closed_at"
+                " FROM roster_student_group ORDER BY school_id, term_code, group_code"
+            )
+        )
+        return [tuple(row) for row in result]
+
+
+async def test_round_trip_keeps_string_keys_epoch_seconds_and_null(
+    session_factory: Factory, engine: AsyncEngine
+) -> None:
+    added = await unit_of_work(session_factory, lambda: repository.add(SCHOOL, KEY, "Year 1"))
+    loaded = await unit_of_work(session_factory, lambda: repository.get(SCHOOL, KEY, lock=False))
+
+    assert loaded == added
+    assert (loaded.key, loaded.closed_at) == (KEY, None)
+    assert type(loaded.created_at) is int
+    assert await stored_rows(engine) == [
+        (SCHOOL, KEY.term_code, KEY.group_code, "Year 1", added.created_at, None)
+    ]
+
+    closed_at = added.created_at + 3600
+    closed = added.change(name="Year 1 A", closed_at=closed_at)
+    await unit_of_work(session_factory, lambda: repository.update(closed))
+    assert (
+        await unit_of_work(session_factory, lambda: repository.get(SCHOOL, KEY, lock=True))
+        == closed
+    )
+    assert (await stored_rows(engine))[0][3:] == ("Year 1 A", added.created_at, closed_at)
+
+    reopened = closed.change(name=closed.name, closed_at=None)
+    await unit_of_work(session_factory, lambda: repository.update(reopened))
+    assert (await stored_rows(engine))[0][5] is None
+
+
+async def test_model_primary_key_matches_the_database_order(engine: AsyncEngine) -> None:
+    async with engine.connect() as connection:
+        reflected = await connection.run_sync(
+            lambda sync: inspect(sync).get_pk_constraint("roster_student_group")
+        )
+
+    table = StudentGroupModel.metadata.tables[StudentGroupModel.__tablename__]
+    declared = [column.name for column in table.primary_key.columns]
+    assert reflected["constrained_columns"] == declared == ["school_id", "term_code", "group_code"]
+    assert reflected["name"] == "pk_roster_student_group"
+
+
+async def test_created_at_is_the_transaction_start_in_whole_seconds(
+    session_factory: Factory,
+) -> None:
+    async def add_after_a_second() -> tuple[int, datetime]:
+        session = current_session_provider().session
+        started = await session.scalar(select(func.now()))
+        # Any later clock (statement, wall or application time) is at least a second ahead.
+        await session.execute(text("SELECT pg_sleep(1.1)"))
+        added = await repository.add(SCHOOL, KEY, "Year 1")
+        assert started is not None
+        return added.created_at, started
+
+    created_at, started = await unit_of_work(session_factory, add_after_a_second)
+
+    assert created_at == int(started.timestamp())
+
+
+async def test_epoch_seconds_round_down(session_factory: Factory) -> None:
+    moment = datetime(2026, 1, 1, 0, 0, 59, 999_999, tzinfo=UTC)
+
+    async def convert() -> int | None:
+        return await current_session_provider().session.scalar(
+            select(epoch_seconds(literal(moment, DateTime(timezone=True))))
+        )
+
+    assert await unit_of_work(session_factory, convert) == 1_767_225_659
+
+
+async def test_update_changes_only_its_own_school(
+    session_factory: Factory, engine: AsyncEngine
+) -> None:
+    added = await unit_of_work(session_factory, lambda: repository.add(SCHOOL, KEY, "Year 1"))
+    await unit_of_work(session_factory, lambda: repository.add(OTHER_SCHOOL, KEY, "Other"))
+
+    changed = added.change(name="Year 1 A", closed_at=added.created_at)
+    await unit_of_work(session_factory, lambda: repository.update(changed))
+
+    rows = {row[0]: row[3:] for row in await stored_rows(engine)}
+    assert rows[OTHER_SCHOOL] == ("Other", rows[OTHER_SCHOOL][1], None)
+    assert rows[SCHOOL] == ("Year 1 A", added.created_at, added.created_at)
+
+
+async def test_another_school_reads_and_writes_nothing(
+    session_factory: Factory, engine: AsyncEngine
+) -> None:
+    await unit_of_work(session_factory, lambda: repository.add(SCHOOL, KEY, "Year 1"))
+    before = await stored_rows(engine)
+
+    with pytest.raises(StudentGroupNotFound):
+        await unit_of_work(session_factory, lambda: repository.get(OTHER_SCHOOL, KEY, lock=True))
+    with pytest.raises(StudentGroupNotFound):
+        await unit_of_work(session_factory, lambda: repository.delete(OTHER_SCHOOL, KEY))
+    page = await unit_of_work(
+        session_factory, lambda: repository.list(OTHER_SCHOOL, offset=0, limit=20)
+    )
+
+    assert (page.total, page.items) == (0, [])
+    assert await stored_rows(engine) == before
+
+
+async def test_a_duplicate_key_in_the_same_school_already_exists(
+    session_factory: Factory, engine: AsyncEngine
+) -> None:
+    await unit_of_work(session_factory, lambda: repository.add(SCHOOL, KEY, "Year 1"))
+    before = await stored_rows(engine)
+
+    with pytest.raises(StudentGroupAlreadyExists):
+        await unit_of_work(session_factory, lambda: repository.add(SCHOOL, KEY, "Again"))
+    assert await stored_rows(engine) == before
+
+    await unit_of_work(session_factory, lambda: repository.add(OTHER_SCHOOL, KEY, "Year 1"))
+    page = await unit_of_work(session_factory, lambda: repository.list(SCHOOL, offset=0, limit=20))
+    assert page.total == 1
diff --git a/tests/conftest.py b/tests/conftest.py
index e69de29..73cdf1c 100644
--- a/tests/conftest.py
+++ b/tests/conftest.py
@@ -0,0 +1,52 @@
+import asyncio
+from collections.abc import AsyncGenerator, Generator
+from pathlib import Path
+
+import pytest
+from alembic import command
+from alembic.config import Config
+from fast_ddd_adapter.infrastructure import create_engine, create_session_factory
+from fast_ddd_adapter.migrations import add_kernel_versions
+from sqlalchemy import text
+from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
+from testcontainers.community.postgres import PostgresContainer
+
+POSTGRES_IMAGE = "postgres:18"
+SERVICE_ROOT = Path(__file__).parent.parent
+TABLES = ("roster_student_group",)
+
+
+def alembic_config(database_url: str) -> Config:
+    config = Config(str(SERVICE_ROOT / "alembic.ini"))
+    config.set_main_option("sqlalchemy.url", database_url)
+    config.attributes["configure_logging"] = False
+    add_kernel_versions(config)
+    return config
+
+
+@pytest.fixture(scope="session")
+def postgres() -> Generator[PostgresContainer]:
+    with PostgresContainer(POSTGRES_IMAGE, driver="asyncpg") as container:
+        yield container
+
+
+@pytest.fixture(scope="session")
+async def database_url(postgres: PostgresContainer) -> str:
+    """The test database is built by the migrations, so they are tested on every run."""
+    url = postgres.get_connection_url()
+    await asyncio.to_thread(command.upgrade, alembic_config(url), "heads")
+    return url
+
+
+@pytest.fixture(scope="session")
+async def engine(database_url: str) -> AsyncGenerator[AsyncEngine]:
+    engine = create_engine(database_url, application_name="roster-tests", lock_timeout_ms=500)
+    yield engine
+    await engine.dispose()
+
+
+@pytest.fixture
+async def session_factory(engine: AsyncEngine) -> AsyncGenerator[async_sessionmaker[AsyncSession]]:
+    yield create_session_factory(engine)
+    async with engine.begin() as connection:
+        await connection.execute(text(f"TRUNCATE {', '.join(TABLES)}"))
diff --git a/tests/core/__init__.py b/tests/core/__init__.py
new file mode 100644
index 0000000..e69de29
diff --git a/tests/core/test_student_group.py b/tests/core/test_student_group.py
new file mode 100644
index 0000000..7d4277d
--- /dev/null
+++ b/tests/core/test_student_group.py
@@ -0,0 +1,30 @@
+import pytest
+
+from app.core.roster.domain.errors import StudentGroupClosedBeforeCreated
+from app.core.roster.domain.student_group import SchoolId, StudentGroup, StudentGroupKey
+
+GROUP = StudentGroup(
+    school_id=SchoolId("SCH-A"),
+    key=StudentGroupKey(term_code="2026-fall", group_code="G.01"),
+    name="Year 1",
+    created_at=1_767_225_600,
+    closed_at=None,
+)
+
+
+def test_change_sets_and_clears_the_closing_time() -> None:
+    closed = GROUP.change(name="Year 1 A", closed_at=GROUP.created_at)
+
+    assert (closed.name, closed.closed_at) == ("Year 1 A", GROUP.created_at)
+    assert closed.change(name=closed.name, closed_at=None).closed_at is None
+    assert closed.key == GROUP.key
+
+
+def test_a_group_cannot_close_before_it_was_created() -> None:
+    with pytest.raises(StudentGroupClosedBeforeCreated) as raised:
+        GROUP.change(name=GROUP.name, closed_at=GROUP.created_at - 1)
+
+    assert raised.value.params() == {
+        "closedAt": GROUP.created_at - 1,
+        "createdAt": GROUP.created_at,
+    }
diff --git a/tests/port/__init__.py b/tests/port/__init__.py
new file mode 100644
index 0000000..e69de29
diff --git a/tests/port/conftest.py b/tests/port/conftest.py
new file mode 100644
index 0000000..d3850c5
--- /dev/null
+++ b/tests/port/conftest.py
@@ -0,0 +1,32 @@
+from collections.abc import AsyncGenerator
+
+import httpx2
+import pytest
+from fast_ddd_adapter.messaging import create_broker
+from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
+
+from app.bootstrap import Runtime
+from app.main import build_app
+from app.settings import Settings
+from tests.support import JWT_SETTINGS, LegacyTokens
+
+
+@pytest.fixture(scope="session")
+def tokens() -> LegacyTokens:
+    return LegacyTokens(JWT_SETTINGS)
+
+
+@pytest.fixture
+async def client(
+    database_url: str,
+    engine: AsyncEngine,
+    session_factory: async_sessionmaker[AsyncSession],
+    tokens: LegacyTokens,
+) -> AsyncGenerator[httpx2.AsyncClient]:
+    """The real app from ``build_app``; the ASGI transport does not run its lifespan."""
+    settings = Settings(service_name="roster-tests", database_url=database_url, jwt=JWT_SETTINGS)
+    broker = create_broker("amqp://guest:guest@rabbitmq.invalid:5672/")
+    app = build_app(Runtime(settings, engine, session_factory, broker), tokens.verifier())
+    transport = httpx2.ASGITransport(app=app)
+    async with httpx2.AsyncClient(transport=transport, base_url="http://test") as http:
+        yield http
diff --git a/tests/port/test_student_group_api.py b/tests/port/test_student_group_api.py
new file mode 100644
index 0000000..83b459c
--- /dev/null
+++ b/tests/port/test_student_group_api.py
@@ -0,0 +1,224 @@
+from typing import Any
+
+import httpx2
+import pytest
+from sqlalchemy import text
+from sqlalchemy.ext.asyncio import AsyncEngine
+
+from tests.support import ALL_PERMISSIONS, LegacyTokens
+
+SCHOOL = "SCH-A"
+OTHER_SCHOOL = "SCH-B"
+ITEM = "/student-groups/2026-fall/G.01"
+BODY = {"termCode": "2026-fall", "groupCode": "G.01", "name": "Year 1"}
+
+
+async def stored_rows(engine: AsyncEngine) -> list[tuple[Any, ...]]:
+    async with engine.connect() as connection:
+        result = await connection.execute(
+            text("SELECT * FROM roster_student_group ORDER BY school_id, term_code, group_code")
+        )
+        return [tuple(row) for row in result]
+
+
+async def create(client: httpx2.AsyncClient, tokens: LegacyTokens) -> dict[str, Any]:
+    response = await client.post("/student-groups", json=BODY, headers=tokens.school(SCHOOL))
+    assert response.status_code == 201, response.text
+    return response.json()
+
+
+async def test_a_school_reads_and_writes_its_groups(
+    client: httpx2.AsyncClient, tokens: LegacyTokens
+) -> None:
+    headers = tokens.school(SCHOOL)
+    response = await client.post("/student-groups", json=BODY, headers=headers)
+    created = response.json()
+
+    assert response.headers["Location"] == ITEM
+    assert created == {**BODY, "createdAt": created["createdAt"], "closedAt": None}
+    assert type(created["createdAt"]) is int
+    assert (await client.get(ITEM, headers=headers)).json() == created
+
+    closing = created["createdAt"] + 60
+    closed = await client.patch(ITEM, json={"closedAt": closing}, headers=headers)
+    assert closed.json() == {**created, "closedAt": closing}
+    renamed = await client.patch(ITEM, json={"name": "Year 1 A"}, headers=headers)
+    assert renamed.json() == {**created, "name": "Year 1 A", "closedAt": closing}
+    reopened = await client.patch(ITEM, json={"closedAt": None}, headers=headers)
+    assert reopened.json()["closedAt"] is None
+
+    listed = await client.get("/student-groups", headers=headers)
+    assert listed.json() == {"total": 1, "items": [reopened.json()]}
+    assert (await client.delete(ITEM, headers=headers)).status_code == 204
+    missing = await client.get(ITEM, headers=headers)
+    assert (missing.status_code, missing.json()["code"]) == (404, "roster.student_group.not_found")
+
+
+async def test_a_school_without_groups_lists_nothing(
+    client: httpx2.AsyncClient, tokens: LegacyTokens
+) -> None:
+    await create(client, tokens)
+
+    listed = await client.get("/student-groups", headers=tokens.school(OTHER_SCHOOL))
+
+    assert listed.json() == {"total": 0, "items": []}
+
+
+async def test_a_token_without_a_school_is_forbidden(
+    client: httpx2.AsyncClient, tokens: LegacyTokens, engine: AsyncEngine
+) -> None:
+    headers = tokens.authorization({})
+
+    listed = await client.get("/student-groups", headers=headers)
+    created = await client.post("/student-groups", json=BODY, headers=headers)
+
+    for response in (listed, created):
+        assert (response.status_code, response.json()["code"]) == (403, "auth.permission_denied")
+    assert await stored_rows(engine) == []
+
+
+@pytest.mark.parametrize("claim", [42, "", "   ", "S" * 37, "SCH/A", " SCH-A"])
+async def test_a_malformed_school_claim_is_an_invalid_token(
+    client: httpx2.AsyncClient, tokens: LegacyTokens, engine: AsyncEngine, claim: object
+) -> None:
+    response = await client.post(
+        "/student-groups", json=BODY, headers=tokens.authorization({"school_id": claim})
+    )
+
+    assert (response.status_code, response.json()["code"]) == (401, "auth.token_invalid")
+    assert response.headers["WWW-Authenticate"] == 'Bearer error="invalid_token"'
+    assert await stored_rows(engine) == []
+
+
+@pytest.mark.parametrize(
+    ("method", "path", "permission"),
+    [
+        ("GET", "/student-groups", "student_group:read"),
+        ("GET", ITEM, "student_group:read"),
+        ("POST", "/student-groups", "student_group:create"),
+        ("PATCH", ITEM, "student_group:update"),
+        ("DELETE", ITEM, "student_group:delete"),
+    ],
+)
+async def test_each_route_requires_its_own_permission(
+    client: httpx2.AsyncClient,
+    tokens: LegacyTokens,
+    engine: AsyncEngine,
+    method: str,
+    path: str,
+    permission: str,
+) -> None:
+    await create(client, tokens)
+    before = await stored_rows(engine)
+    others = [p for p in ALL_PERMISSIONS if p != permission]
+    body = BODY if method == "POST" else {"name": "Changed"} if method == "PATCH" else None
+
+    response = await client.request(method, path, json=body, headers=tokens.school(SCHOOL, others))
+
+    assert (response.status_code, response.json()["code"]) == (403, "auth.permission_denied")
+    assert await stored_rows(engine) == before
+
+
+async def test_another_school_gets_not_found_and_changes_nothing(
+    client: httpx2.AsyncClient, tokens: LegacyTokens, engine: AsyncEngine
+) -> None:
+    await create(client, tokens)
+    before = await stored_rows(engine)
+    headers = tokens.school(OTHER_SCHOOL)
+
+    responses = [
+        await client.get(ITEM, headers=headers),
+        await client.patch(ITEM, json={"closedAt": None, "name": "Taken"}, headers=headers),
+        await client.delete(ITEM, headers=headers),
+    ]
+
+    for response in responses:
+        assert (response.status_code, response.json()["code"]) == (
+            404,
+            "roster.student_group.not_found",
+        )
+    assert await stored_rows(engine) == before
+
+
+async def test_a_duplicate_group_is_a_conflict(
+    client: httpx2.AsyncClient, tokens: LegacyTokens, engine: AsyncEngine
+) -> None:
+    await create(client, tokens)
+    before = await stored_rows(engine)
+
+    response = await client.post(
+        "/student-groups", json={**BODY, "name": "Again"}, headers=tokens.school(SCHOOL)
+    )
+
+    assert (response.status_code, response.json()["code"]) == (
+        409,
+        "roster.student_group.already_exists",
+    )
+    assert await stored_rows(engine) == before
+
+
+@pytest.mark.parametrize(
+    "body",
+    [
+        {**BODY, "termCode": ""},
+        {**BODY, "termCode": "T" * 37},
+        {**BODY, "groupCode": "G 01"},
+        {**BODY, "groupCode": "G/01"},
+        {**BODY, "groupCode": "."},
+        {**BODY, "groupCode": ".."},
+        {**BODY, "termCode": ".."},
+    ],
+)
+async def test_invalid_ids_are_rejected(
+    client: httpx2.AsyncClient, tokens: LegacyTokens, engine: AsyncEngine, body: dict[str, Any]
+) -> None:
+    response = await client.post("/student-groups", json=body, headers=tokens.school(SCHOOL))
+
+    assert (response.status_code, response.json()["code"]) == (422, "validation.failed")
+    assert await stored_rows(engine) == []
+
+
+@pytest.mark.parametrize("closed_at", ["1767225600", 1767225600.0, -1, 2**63, True])
+async def test_times_must_be_integer_epoch_seconds(
+    client: httpx2.AsyncClient, tokens: LegacyTokens, engine: AsyncEngine, closed_at: object
+) -> None:
+    await create(client, tokens)
+    before = await stored_rows(engine)
+
+    response = await client.patch(ITEM, json={"closedAt": closed_at}, headers=tokens.school(SCHOOL))
+
+    assert (response.status_code, response.json()["code"]) == (422, "validation.failed")
+    assert await stored_rows(engine) == before
+
+
+async def test_a_group_cannot_close_before_it_was_created(
+    client: httpx2.AsyncClient, tokens: LegacyTokens, engine: AsyncEngine
+) -> None:
+    created = await create(client, tokens)
+    before = await stored_rows(engine)
+
+    response = await client.patch(
+        ITEM, json={"closedAt": created["createdAt"] - 1}, headers=tokens.school(SCHOOL)
+    )
+
+    assert (response.status_code, response.json()["code"]) == (
+        422,
+        "roster.student_group.closed_before_created",
+    )
+    assert await stored_rows(engine) == before
+
+
+@pytest.mark.parametrize(
+    ("path", "status"),
+    [
+        ("/student-groups/2026%20fall/G.01", 422),
+        ("/student-groups/2026-fall/G%2F01", 404),
+        ("/student-groups//G.01", 404),
+    ],
+)
+async def test_path_ids_outside_the_legacy_pattern_match_no_group(
+    client: httpx2.AsyncClient, tokens: LegacyTokens, path: str, status: int
+) -> None:
+    response = await client.get(path, headers=tokens.school(SCHOOL))
+
+    assert response.status_code == status
diff --git a/tests/support.py b/tests/support.py
index e69de29..481562f 100644
--- a/tests/support.py
+++ b/tests/support.py
@@ -0,0 +1,66 @@
+"""Shared test doubles: tokens that carry the legacy school claim."""
+
+import time
+from collections.abc import Mapping, Sequence
+from typing import Any
+
+import httpx2
+import jwt
+from cryptography.hazmat.primitives.asymmetric import rsa
+from fast_ddd_port.auth import JwtVerifier
+from fast_ddd_port.settings import JwtSettings
+from jwt.algorithms import RSAAlgorithm
+
+from app.port.restful.roster.legacy_tenant import SCHOOL_ID_CLAIM
+
+JWT_SETTINGS = JwtSettings(
+    issuer="https://issuer.test",
+    audience="roster-tests",
+    jwks_url="https://issuer.test/jwks",
+    user_id_claim="sub",
+    organization_id_claim="org",
+    permissions_claim="scope",
+    permissions_format="space_separated",
+)
+ALL_PERMISSIONS = (
+    "student_group:read",
+    "student_group:create",
+    "student_group:update",
+    "student_group:delete",
+)
+KEY_ID = "legacy-test-key"
+
+
+class LegacyTokens:
+    """Signs RS256 tokens with any claims; ``TokenFactory`` signs only a UUID organization."""
+
+    def __init__(self, settings: JwtSettings) -> None:
+        self.settings = settings
+        self._key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
+        public = RSAAlgorithm.to_jwk(self._key.public_key(), as_dict=True)
+        self.jwks: dict[str, Any] = {"keys": [{**public, "kid": KEY_ID, "alg": "RS256"}]}
+
+    def verifier(self) -> JwtVerifier:
+        transport = httpx2.MockTransport(lambda _: httpx2.Response(200, json=self.jwks))
+        return JwtVerifier(self.settings, httpx2.AsyncClient(transport=transport))
+
+    def authorization(
+        self, claims: Mapping[str, object], permissions: Sequence[str] = ALL_PERMISSIONS
+    ) -> dict[str, str]:
+        now = int(time.time())
+        payload: dict[str, object] = {
+            "iss": self.settings.issuer,
+            "aud": self.settings.audience,
+            self.settings.user_id_claim: "user-1",
+            self.settings.permissions_claim: " ".join(permissions),
+            "iat": now,
+            "exp": now + 300,
+            **claims,
+        }
+        token = jwt.encode(payload, self._key, algorithm="RS256", headers={"kid": KEY_ID})
+        return {"Authorization": f"Bearer {token}"}
+
+    def school(
+        self, school_id: str, permissions: Sequence[str] = ALL_PERMISSIONS
+    ) -> dict[str, str]:
+        return self.authorization({SCHOOL_ID_CLAIM: school_id}, permissions)
diff --git a/tests/test_error_catalog.py b/tests/test_error_catalog.py
new file mode 100644
index 0000000..d231c0c
--- /dev/null
+++ b/tests/test_error_catalog.py
@@ -0,0 +1,35 @@
+import json
+import re
+from pathlib import Path
+from typing import Any
+
+from fast_ddd_devtools.error_catalog import main
+
+from app.core.roster.domain import errors
+
+
+def catalog(tmp_path: Path) -> dict[str, dict[str, Any]]:
+    output = tmp_path / "errors.json"
+    assert main([errors.__name__, "--output", str(output)]) == 0
+    return {entry["code"]: entry for entry in json.loads(output.read_text())}
+
+
+def test_service_codes_are_listed_with_status_and_params(tmp_path: Path) -> None:
+    entries = catalog(tmp_path)
+
+    assert {
+        code: (entry["status"], entry["params"])
+        for code, entry in entries.items()
+        if code.startswith("roster.")
+    } == {
+        "roster.student_group.already_exists": (409, []),
+        "roster.student_group.closed_before_created": (422, ["closedAt", "createdAt"]),
+        "roster.student_group.not_found": (404, ["termCode", "groupCode"]),
+    }
+
+
+def test_message_placeholders_match_params(tmp_path: Path) -> None:
+    for code, entry in catalog(tmp_path).items():
+        if "message" in entry:
+            placeholders = sorted(re.findall(r"{(\w+)}", entry["message"]))
+            assert placeholders == sorted(entry["params"]), code
```

## Required tests

- Round trip on PostgreSQL: a row written through the repository reads back equal, and raw SQL shows the same string ids, the same integer seconds and `NULL` (`test_round_trip_keeps_string_keys_epoch_seconds_and_null`).
- The reflected primary key has the model's column order and the database's constraint name (`test_model_primary_key_matches_the_database_order`).
- The creation time equals the transaction start in whole seconds (`test_created_at_is_the_transaction_start_in_whole_seconds`), and the conversion rounds a fixed time down (`test_epoch_seconds_round_down`).
- Another tenant reads, changes and deletes nothing through the repository (`test_another_school_reads_and_writes_nothing`), an update leaves the same key in another tenant unchanged (`test_update_changes_only_its_own_school`), and gets 404 over HTTP with the rows unchanged (`test_another_school_gets_not_found_and_changes_nothing`).
- Over HTTP with the real app: a legal tenant reads and writes its rows and a tenant without rows lists nothing; a token without the claim is 403, a malformed claim is 401 with `WWW-Authenticate`; each route rejects a token without its own permission; a duplicate key is 409; invalid ids (including ids made only of dots) and times are 422 and an empty or `/` path segment is 404; every rejected request leaves the rows unchanged.
- The error catalog lists the service codes with their params.
- The framework applies this patch in CI and runs the service's `make check`. It then swaps the key order, stores milliseconds and removes the tenant condition, and checks that the tests named above fail.

## Pitfalls

- The tenant condition is the only guard: build it in one function (`_in_school` in the worked example), use it in every statement, and test every method that uses it.
- Register the primary key under the database's real constraint name. A name the database does not have leaves the violation unmapped, and the request fails with 500.
- Run the INSERT inside the operation passed to `execute()`, so a key conflict becomes the `DomainError` before the transaction ends.
- `now()` is the transaction start: two rows created in one transaction get the same second.
- Starlette decodes `%2F` before routing, so an id containing `/` never reaches the route; that is why the pattern excludes it. HTTP clients remove `.` and `..` path segments before sending, so the pattern starts with a letter or digit.

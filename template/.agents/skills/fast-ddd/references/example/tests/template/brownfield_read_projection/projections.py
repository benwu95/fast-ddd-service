import asyncio
from collections import Counter
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, cast
from uuid import UUID

from fast_ddd.context import User, unit_of_work_context
from fast_ddd_adapter.controller import execute
from fast_ddd_adapter.session import (
    SessionProvider,
    current_session_provider,
    session_provider_scope,
)
from fast_ddd_port.auth import Principal, ensure_permission
from sqlalchemy import (
    ColumnElement,
    MetaData,
    Select,
    UniqueConstraint,
    func,
    or_,
    select,
    text,
)
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import InstrumentedAttribute

from .models import BrownfieldBase, DocumentMetadata, DocumentRecord

type PayloadState = Literal["sql_null", "json_null", "value"]

READ_PERMISSION = "document:read"

_SORT_COLUMNS: dict[str, InstrumentedAttribute[Any]] = {
    "priority": DocumentRecord.priority,
    "updatedAt": DocumentRecord.updated_at,
    "title": DocumentRecord.title,
    "id": DocumentRecord.id,
}


class DocumentNotFoundError(LookupError):
    """Raised when a document does not exist or falls outside the caller's read scope."""


class InvalidSortFieldError(ValueError):
    """Raised when an unknown sort field is requested."""


@dataclass(frozen=True, slots=True)
class ReadScope:
    organization_id: UUID
    user_id: str
    permissions: frozenset[str]


def require_read_permission(scope: ReadScope) -> None:
    """Enforce ``document:read`` via the kernel's authorization guard."""
    principal = Principal(
        user=User(id=scope.user_id),
        organization_id=scope.organization_id,
        permissions=scope.permissions,
        claims={},
    )
    ensure_permission(principal, READ_PERMISSION)


def document_scope_predicates(scope: ReadScope) -> tuple[ColumnElement[bool], ...]:
    """Return identical tenant and visibility predicates shared by ORM and projected queries."""
    return (
        DocumentRecord.organization_id == scope.organization_id,
        or_(
            DocumentRecord.visibility == "org",
            DocumentRecord.owner_id == scope.user_id,
        ),
    )


def _classify_payload(
    is_sql_null: bool, jsonb_type: str | None, value: Any
) -> tuple[PayloadState, Any]:
    if is_sql_null:
        return "sql_null", None
    if jsonb_type == "null":
        return "json_null", None
    return "value", value


@dataclass(frozen=True, slots=True)
class DocumentListItem:
    id: UUID
    title: str
    priority: int
    summary: str | None
    display_badge: str | None
    payload_state: PayloadState
    payload: Any
    updated_at: datetime

    def to_wire(self) -> dict[str, Any]:
        return {
            "id": str(self.id),
            "title": self.title,
            "priority": self.priority,
            "summary": self.summary,
            "displayBadge": self.display_badge,
            "payloadState": self.payload_state,
            "payload": self.payload,
            "updatedAt": self.updated_at.isoformat(),
        }


def _make_list_item(
    *,
    doc_id: UUID,
    title: str,
    priority: int,
    summary: str | None,
    display_badge: str | None,
    is_sql_null: bool,
    jsonb_type: str | None,
    raw_payload: Any,
    updated_at: datetime,
) -> DocumentListItem:
    payload_state, payload_value = _classify_payload(is_sql_null, jsonb_type, raw_payload)
    return DocumentListItem(
        id=doc_id,
        title=title,
        priority=priority,
        summary=summary,
        display_badge=display_badge,
        payload_state=payload_state,
        payload=payload_value,
        updated_at=updated_at,
    )


def _build_list_item(row: Any) -> DocumentListItem:
    return _make_list_item(
        doc_id=row.id,
        title=row.title,
        priority=row.priority,
        summary=row.summary,
        display_badge=row.display_badge,
        is_sql_null=bool(row.payload_is_sql_null),
        jsonb_type=row.payload_jsonb_type,
        raw_payload=row.payload,
        updated_at=row.updated_at,
    )


@dataclass(frozen=True, slots=True)
class DocumentDetailView:
    id: UUID
    owner_id: str
    visibility: str
    title: str
    priority: int
    summary: str | None
    display_badge: str | None
    payload_state: PayloadState
    payload: Any
    large_body: str
    created_at: datetime
    updated_at: datetime

    def to_wire(self) -> dict[str, Any]:
        return {
            "id": str(self.id),
            "ownerId": self.owner_id,
            "visibility": self.visibility,
            "title": self.title,
            "priority": self.priority,
            "summary": self.summary,
            "displayBadge": self.display_badge,
            "payloadState": self.payload_state,
            "payload": self.payload,
            "largeBody": self.large_body,
            "createdAt": self.created_at.isoformat(),
            "updatedAt": self.updated_at.isoformat(),
        }


def _make_detail_view(
    *,
    doc_id: UUID,
    owner_id: str,
    visibility: str,
    title: str,
    priority: int,
    summary: str | None,
    display_badge: str | None,
    is_sql_null: bool,
    jsonb_type: str | None,
    raw_payload: Any,
    large_body: str,
    created_at: datetime,
    updated_at: datetime,
) -> DocumentDetailView:
    payload_state, payload_value = _classify_payload(is_sql_null, jsonb_type, raw_payload)
    return DocumentDetailView(
        id=doc_id,
        owner_id=owner_id,
        visibility=visibility,
        title=title,
        priority=priority,
        summary=summary,
        display_badge=display_badge,
        payload_state=payload_state,
        payload=payload_value,
        large_body=large_body,
        created_at=created_at,
        updated_at=updated_at,
    )


@dataclass(frozen=True, slots=True)
class DocumentPage:
    total: int
    offset: int
    limit: int
    items: tuple[DocumentListItem, ...]

    def to_wire(self) -> dict[str, Any]:
        return {
            "total": self.total,
            "offset": self.offset,
            "limit": self.limit,
            "items": [item.to_wire() for item in self.items],
        }


def _resolve_order_by(
    sort_by: str, *, descending: bool, deterministic_tie_break: bool
) -> tuple[ColumnElement[Any], ...]:
    column = _SORT_COLUMNS.get(sort_by)
    if column is None:
        raise InvalidSortFieldError(f"unsupported sort field: {sort_by!r}")
    primary: ColumnElement[Any] = column.desc() if descending else column.asc()
    if not deterministic_tie_break or sort_by == "id":
        return (primary,)
    return (primary, DocumentRecord.id.asc())


def can_omit_left_join_for_count(
    metadata: MetaData,
    child_table_name: str,
    join_column_name: str,
) -> bool:
    """Verify whether a LEFT JOIN to ``child_table_name`` cannot multiply parent rows."""
    table = metadata.tables.get(child_table_name)
    if table is None or join_column_name not in table.columns:
        return False
    pk_cols = tuple(col.name for col in table.primary_key.columns)
    if pk_cols == (join_column_name,):
        return True
    for constraint in table.constraints:
        if isinstance(constraint, UniqueConstraint) and tuple(
            col.name for col in constraint.columns
        ) == (join_column_name,):
            return True
    join_column = table.c[join_column_name]
    for index in table.indexes:
        pg_opts = cast(Mapping[str, Any] | None, index.dialect_options.get("postgresql"))
        pg_where = pg_opts.get("where") if pg_opts is not None else None
        if (
            index.unique
            and pg_where is None
            and index.dialect_kwargs.get("postgresql_where") is None
            and len(index.expressions) == 1
            and index.expressions[0] is join_column
        ):
            return True
    return False


def assert_tie_compatible_page_equivalence(
    legacy_items: Sequence[DocumentListItem],
    projected_items: Sequence[DocumentListItem],
    tie_key: Callable[[DocumentListItem], Any],
) -> None:
    """Verify compatibility when legacy ordering was undefined within equal ``tie_key`` groups."""
    if len(legacy_items) != len(projected_items):
        raise AssertionError(
            f"page length mismatch: legacy={len(legacy_items)}, projected={len(projected_items)}"
        )
    if not legacy_items:
        return
    legacy_groups = [tie_key(item) for item in legacy_items]
    projected_groups = [tie_key(item) for item in projected_items]
    if legacy_groups != projected_groups:
        raise AssertionError(
            f"sort group sequence differs: legacy={legacy_groups}, projected={projected_groups}"
        )
    index = 0
    while index < len(legacy_items):
        group_val = tie_key(legacy_items[index])
        end = index + 1
        while end < len(legacy_items) and tie_key(legacy_items[end]) == group_val:
            end += 1
        legacy_ids = Counter(item.id for item in legacy_items[index:end])
        projected_ids = Counter(item.id for item in projected_items[index:end])
        if legacy_ids != projected_ids:
            raise AssertionError(
                f"tie group {group_val!r} items differ: "
                f"legacy={legacy_ids}, projected={projected_ids}"
            )
        legacy_by_id = {item.id: item.to_wire() for item in legacy_items[index:end]}
        projected_by_id = {item.id: item.to_wire() for item in projected_items[index:end]}
        if legacy_by_id != projected_by_id:
            raise AssertionError(f"wire payload mismatch inside tie group {group_val!r}")
        index = end


def build_projected_list_statement(
    scope: ReadScope,
    *,
    offset: int,
    limit: int,
    sort_by: str = "priority",
    descending: bool = False,
) -> Select[Any]:
    predicates = document_scope_predicates(scope)
    order_by = _resolve_order_by(sort_by, descending=descending, deterministic_tie_break=True)
    stmt = (
        select(
            DocumentRecord.id,
            DocumentRecord.title,
            DocumentRecord.priority,
            DocumentRecord.summary,
            DocumentMetadata.display_badge,
            DocumentRecord.payload.is_(None).label("payload_is_sql_null"),
            func.jsonb_typeof(DocumentRecord.payload).label("payload_jsonb_type"),
            DocumentRecord.payload,
            DocumentRecord.updated_at,
        )
        .outerjoin(DocumentMetadata, DocumentMetadata.document_id == DocumentRecord.id)
        .where(*predicates)
        .order_by(*order_by)
        .offset(offset)
        .limit(limit)
    )
    return cast(Select[Any], stmt)


def build_projected_count_statement(scope: ReadScope) -> Select[int]:
    if not can_omit_left_join_for_count(
        BrownfieldBase.metadata,
        DocumentMetadata.__tablename__,
        "document_id",
    ):
        raise RuntimeError("cannot omit LEFT JOIN without verified uniqueness constraint")
    predicates = document_scope_predicates(scope)
    return select(func.count(DocumentRecord.id)).select_from(DocumentRecord).where(*predicates)


def build_legacy_count_statement(scope: ReadScope) -> Select[int]:
    predicates = document_scope_predicates(scope)
    return (
        select(func.count(DocumentRecord.id))
        .select_from(DocumentRecord)
        .outerjoin(DocumentMetadata, DocumentMetadata.document_id == DocumentRecord.id)
        .where(*predicates)
    )


class OrmDocumentReader:
    """Legacy ORM reader loading full mapped entities for baseline comparison."""

    async def list_documents(
        self,
        session: AsyncSession,
        scope: ReadScope,
        *,
        offset: int = 0,
        limit: int = 20,
        sort_by: str = "priority",
        descending: bool = False,
        deterministic_tie_break: bool = True,
    ) -> DocumentPage:
        require_read_permission(scope)
        predicates = document_scope_predicates(scope)
        order_by = _resolve_order_by(
            sort_by,
            descending=descending,
            deterministic_tie_break=deterministic_tie_break,
        )
        total = int((await session.execute(build_legacy_count_statement(scope))).scalar_one())
        stmt = (
            select(
                DocumentRecord,
                DocumentMetadata,
                DocumentRecord.payload.is_(None).label("payload_is_sql_null"),
                func.jsonb_typeof(DocumentRecord.payload).label("payload_jsonb_type"),
            )
            .outerjoin(DocumentMetadata, DocumentMetadata.document_id == DocumentRecord.id)
            .where(*predicates)
            .order_by(*order_by)
            .offset(offset)
            .limit(limit)
        )
        rows = (await session.execute(stmt)).all()
        items: list[DocumentListItem] = []
        for record, meta, is_sql_null, jsonb_type in rows:
            optional_meta = cast(DocumentMetadata | None, meta)
            items.append(
                _make_list_item(
                    doc_id=record.id,
                    title=record.title,
                    priority=record.priority,
                    summary=record.summary,
                    display_badge=(
                        optional_meta.display_badge if optional_meta is not None else None
                    ),
                    is_sql_null=bool(is_sql_null),
                    jsonb_type=jsonb_type,
                    raw_payload=record.payload,
                    updated_at=record.updated_at,
                )
            )
        return DocumentPage(total=total, offset=offset, limit=limit, items=tuple(items))

    async def get_document(
        self,
        session: AsyncSession,
        scope: ReadScope,
        document_id: UUID,
    ) -> DocumentDetailView:
        require_read_permission(scope)
        predicates = document_scope_predicates(scope)
        stmt = (
            select(
                DocumentRecord,
                DocumentMetadata,
                DocumentRecord.payload.is_(None).label("payload_is_sql_null"),
                func.jsonb_typeof(DocumentRecord.payload).label("payload_jsonb_type"),
            )
            .outerjoin(DocumentMetadata, DocumentMetadata.document_id == DocumentRecord.id)
            .where(DocumentRecord.id == document_id, *predicates)
        )
        row = (await session.execute(stmt)).one_or_none()
        if row is None:
            raise DocumentNotFoundError(str(document_id))
        record, meta, is_sql_null, jsonb_type = row
        optional_meta = cast(DocumentMetadata | None, meta)
        return _make_detail_view(
            doc_id=record.id,
            owner_id=record.owner_id,
            visibility=record.visibility,
            title=record.title,
            priority=record.priority,
            summary=record.summary,
            display_badge=optional_meta.display_badge if optional_meta is not None else None,
            is_sql_null=bool(is_sql_null),
            jsonb_type=jsonb_type,
            raw_payload=record.payload,
            large_body=record.large_body,
            created_at=record.created_at,
            updated_at=record.updated_at,
        )

    async def read_twice_in_same_session(
        self,
        session: AsyncSession,
        scope: ReadScope,
        document_id: UUID,
        after_first_read: Callable[[], Awaitable[None]],
    ) -> tuple[str, str]:
        require_read_permission(scope)
        # Keep the ORM instance referenced (as SessionProvider.keep_loaded does) so the
        # Session identity map retains it across statements.
        stmt = select(DocumentRecord).where(
            DocumentRecord.id == document_id,
            *document_scope_predicates(scope),
        )
        cached_record = (await session.execute(stmt)).scalar_one()
        first_title = cached_record.title
        await after_first_read()
        second = await self.get_document(session, scope, document_id)
        return first_title, second.title


class ProjectedDocumentReader:
    """Service-owned scalar/DTO projection reader preserving contract and metadata."""

    async def list_documents(
        self,
        session: AsyncSession,
        scope: ReadScope,
        *,
        offset: int = 0,
        limit: int = 20,
        sort_by: str = "priority",
        descending: bool = False,
    ) -> DocumentPage:
        require_read_permission(scope)
        total = int((await session.execute(build_projected_count_statement(scope))).scalar_one())
        stmt = build_projected_list_statement(
            scope,
            offset=offset,
            limit=limit,
            sort_by=sort_by,
            descending=descending,
        )
        rows = (await session.execute(stmt)).all()
        items = tuple(_build_list_item(row) for row in rows)
        return DocumentPage(total=total, offset=offset, limit=limit, items=items)

    async def get_document(
        self,
        session: AsyncSession,
        scope: ReadScope,
        document_id: UUID,
    ) -> DocumentDetailView:
        require_read_permission(scope)
        predicates = document_scope_predicates(scope)
        stmt = (
            select(
                DocumentRecord.id,
                DocumentRecord.owner_id,
                DocumentRecord.visibility,
                DocumentRecord.title,
                DocumentRecord.priority,
                DocumentRecord.summary,
                DocumentMetadata.display_badge,
                DocumentRecord.payload.is_(None).label("payload_is_sql_null"),
                func.jsonb_typeof(DocumentRecord.payload).label("payload_jsonb_type"),
                DocumentRecord.payload,
                DocumentRecord.large_body,
                DocumentRecord.created_at,
                DocumentRecord.updated_at,
            )
            .outerjoin(DocumentMetadata, DocumentMetadata.document_id == DocumentRecord.id)
            .where(DocumentRecord.id == document_id, *predicates)
        )
        row = (await session.execute(stmt)).one_or_none()
        if row is None:
            raise DocumentNotFoundError(str(document_id))
        return _make_detail_view(
            doc_id=row.id,
            owner_id=row.owner_id,
            visibility=row.visibility,
            title=row.title,
            priority=row.priority,
            summary=row.summary,
            display_badge=row.display_badge,
            is_sql_null=bool(row.payload_is_sql_null),
            jsonb_type=row.payload_jsonb_type,
            raw_payload=row.payload,
            large_body=row.large_body,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )

    async def read_twice_read_committed(
        self,
        session: AsyncSession,
        scope: ReadScope,
        document_id: UUID,
        after_first_read: Callable[[], Awaitable[None]],
    ) -> tuple[str, str]:
        first = await self.get_document(session, scope, document_id)
        await after_first_read()
        second = await self.get_document(session, scope, document_id)
        return first.title, second.title

    async def read_twice_with_explicit_snapshot(
        self,
        session: AsyncSession,
        scope: ReadScope,
        document_id: UUID,
        after_first_read: Callable[[], Awaitable[None]],
    ) -> tuple[DocumentDetailView, DocumentDetailView]:
        snapshot = await self.get_document(session, scope, document_id)
        await after_first_read()
        return snapshot, snapshot

    async def read_twice_repeatable_read(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        scope: ReadScope,
        document_id: UUID,
        after_first_read: Callable[[], Awaitable[None]],
    ) -> tuple[str, str]:
        provider = SessionProvider(session_factory)

        async def run_in_tx() -> tuple[str, str]:
            session = current_session_provider().session
            await session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"))
            first = await self.get_document(session, scope, document_id)
            await after_first_read()
            second = await self.get_document(session, scope, document_id)
            return first.title, second.title

        with (
            unit_of_work_context(
                user=User(id=scope.user_id),
                organization_id=scope.organization_id,
            ),
            session_provider_scope(provider),
        ):
            return await execute(run_in_tx)


async def get_document_with_external_enrichment[T](
    session_factory: async_sessionmaker[AsyncSession],
    reader: ProjectedDocumentReader,
    scope: ReadScope,
    document_id: UUID,
    enrich: Callable[[DocumentDetailView], Awaitable[T]],
    *,
    timeout_seconds: float,
) -> tuple[DocumentDetailView, T]:
    """Read projection inside execute(), release DB connection, then run external I/O."""
    require_read_permission(scope)
    provider = SessionProvider(session_factory)

    async def load_projection() -> DocumentDetailView:
        return await reader.get_document(current_session_provider().session, scope, document_id)

    with (
        unit_of_work_context(
            user=User(id=scope.user_id),
            organization_id=scope.organization_id,
        ),
        session_provider_scope(provider),
    ):
        detail = await execute(load_projection)
        if current_session_provider().is_active:
            raise RuntimeError("DB session must be released before starting external I/O")

    async with asyncio.timeout(timeout_seconds):
        enriched = await enrich(detail)
    return detail, enriched

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Index,
    MetaData,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class BrownfieldBase(DeclarativeBase):
    """Dedicated ORM metadata for the brownfield read-projection reference fixture."""


class DocumentRecord(BrownfieldBase):
    __tablename__ = "brownfield_document"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    organization_id: Mapped[UUID] = mapped_column(index=True)
    owner_id: Mapped[str] = mapped_column(String(128))
    visibility: Mapped[str] = mapped_column(String(16))
    title: Mapped[str] = mapped_column(String(200))
    priority: Mapped[int]
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    # JSONB nullable column used to exercise SQL NULL vs top-level JSON null vs JSON object.
    payload: Mapped[Any] = mapped_column(JSONB, nullable=True)
    large_body: Mapped[str] = mapped_column(Text)
    audit_blob: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        Index(
            "ix_brownfield_document_org_priority_id",
            "organization_id",
            "priority",
            "id",
        ),
    )


class DocumentMetadata(BrownfieldBase):
    __tablename__ = "brownfield_document_meta"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    document_id: Mapped[UUID] = mapped_column(
        ForeignKey("brownfield_document.id", ondelete="CASCADE")
    )
    display_badge: Mapped[str | None] = mapped_column(String(64), nullable=True)
    internal_notes: Mapped[str] = mapped_column(Text)

    __table_args__ = (
        UniqueConstraint("document_id", name="uq_brownfield_document_meta_document_id"),
    )


class DocumentTag(BrownfieldBase):
    __tablename__ = "brownfield_document_tag"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    document_id: Mapped[UUID] = mapped_column(
        ForeignKey("brownfield_document.id", ondelete="CASCADE")
    )
    tag: Mapped[str] = mapped_column(String(64))

    __table_args__ = (
        UniqueConstraint(
            "document_id",
            "tag",
            name="uq_brownfield_document_tag_document_id_tag",
        ),
    )


@dataclass(frozen=True, slots=True)
class ColumnSnapshot:
    name: str
    type_repr: str
    nullable: bool


@dataclass(frozen=True, slots=True)
class TableSnapshot:
    name: str
    columns: tuple[ColumnSnapshot, ...]
    primary_key: tuple[str, ...]
    unique_constraints: tuple[tuple[str | None, tuple[str, ...]], ...]
    unique_indexes: tuple[tuple[str | None, tuple[str, ...]], ...]
    foreign_keys: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class MetadataSnapshot:
    tables: tuple[TableSnapshot, ...]


def snapshot_metadata(metadata: MetaData) -> MetadataSnapshot:
    """Capture an immutable structural snapshot of SQLAlchemy ORM metadata."""
    table_snapshots: list[TableSnapshot] = []
    for table_name in sorted(metadata.tables):
        table = metadata.tables[table_name]
        columns = tuple(
            ColumnSnapshot(
                name=column.name,
                type_repr=repr(column.type),
                nullable=bool(column.nullable),
            )
            for column in table.columns
        )
        primary_key = tuple(column.name for column in table.primary_key.columns)
        unique_constraints = tuple(
            sorted(
                (
                    (
                        str(constraint.name) if constraint.name is not None else None,
                        tuple(column.name for column in constraint.columns),
                    )
                    for constraint in table.constraints
                    if isinstance(constraint, UniqueConstraint)
                ),
                key=lambda item: (item[0] or "", item[1]),
            )
        )
        unique_indexes = tuple(
            sorted(
                (
                    (
                        str(index.name) if index.name is not None else None,
                        tuple(column.name for column in index.columns),
                    )
                    for index in table.indexes
                    if index.unique
                ),
                key=lambda item: (item[0] or "", item[1]),
            )
        )
        foreign_keys = tuple(
            sorted((fk.parent.name, fk.target_fullname) for fk in table.foreign_keys)
        )
        table_snapshots.append(
            TableSnapshot(
                name=table_name,
                columns=columns,
                primary_key=primary_key,
                unique_constraints=unique_constraints,
                unique_indexes=unique_indexes,
                foreign_keys=foreign_keys,
            )
        )
    return MetadataSnapshot(tables=tuple(table_snapshots))

import asyncio
from collections.abc import AsyncGenerator, Generator
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import UUID, uuid4

import pytest
from fast_ddd_adapter.infrastructure import create_engine, create_session_factory
from fast_ddd_adapter.orm import Base as KernelBase
from fast_ddd_port.problems import HttpProblem
from sqlalchemy import (
    Column,
    Index,
    Integer,
    MetaData,
    Table,
    UniqueConstraint,
    case,
    delete,
    event,
    func,
    insert,
    literal,
    null,
    select,
    text,
)
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from sqlalchemy.pool import QueuePool
from testcontainers.community.postgres import PostgresContainer

from .benchmark import BenchmarkConfig, run_benchmark
from .diagnostics import (
    ExplainAnalyze,
    SqlProbe,
    explain_analyze,
    has_active_sql_probes,
    parse_explain_payload,
)
from .models import BrownfieldBase, DocumentMetadata, DocumentRecord, DocumentTag, snapshot_metadata
from .projections import (
    DocumentNotFoundError,
    InvalidSortFieldError,
    OrmDocumentReader,
    ProjectedDocumentReader,
    ReadScope,
    assert_tie_compatible_page_equivalence,
    build_legacy_count_statement,
    build_projected_count_statement,
    build_projected_list_statement,
    can_omit_left_join_for_count,
    get_document_with_external_enrichment,
)

POSTGRES_IMAGE = "postgres:18"
ORG_A = UUID("11111111-1111-1111-1111-111111111111")
ORG_B = UUID("22222222-2222-2222-2222-222222222222")
USER_ALICE = "user-alice"
USER_BOB = "user-bob"
READ_SCOPE_ALICE = ReadScope(
    organization_id=ORG_A,
    user_id=USER_ALICE,
    permissions=frozenset({"document:read"}),
)
READ_SCOPE_BOB = ReadScope(
    organization_id=ORG_A,
    user_id=USER_BOB,
    permissions=frozenset({"document:read"}),
)
NO_PERMISSION_SCOPE = ReadScope(
    organization_id=ORG_A,
    user_id=USER_ALICE,
    permissions=frozenset(),
)


class SeededFixture:
    def __init__(
        self,
        *,
        sql_null_doc_id: UUID,
        json_null_doc_id: UUID,
        json_value_doc_id: UUID,
        alice_private_doc_id: UUID,
        bob_private_doc_id: UUID,
        other_org_doc_id: UUID,
        tie_doc_ids: tuple[UUID, ...],
        total_alice_visible: int,
    ) -> None:
        self.sql_null_doc_id = sql_null_doc_id
        self.json_null_doc_id = json_null_doc_id
        self.json_value_doc_id = json_value_doc_id
        self.alice_private_doc_id = alice_private_doc_id
        self.bob_private_doc_id = bob_private_doc_id
        self.other_org_doc_id = other_org_doc_id
        self.tie_doc_ids = tie_doc_ids
        self.total_alice_visible = total_alice_visible


@pytest.fixture(scope="session")
def projection_postgres() -> Generator[PostgresContainer]:
    with PostgresContainer(POSTGRES_IMAGE, driver="asyncpg") as container:
        yield container


@pytest.fixture(scope="session")
async def projection_engine(
    projection_postgres: PostgresContainer,
) -> AsyncGenerator[AsyncEngine]:
    engine = create_engine(
        projection_postgres.get_connection_url(),
        application_name="brownfield-read-projection-tests",
        pool_size=4,
        max_overflow=4,
    )
    async with engine.begin() as connection:
        await connection.run_sync(BrownfieldBase.metadata.create_all)
    yield engine
    await engine.dispose()


@pytest.fixture(scope="session")
def projection_session_factory(
    projection_engine: AsyncEngine,
) -> async_sessionmaker[AsyncSession]:
    return create_session_factory(projection_engine)


@pytest.fixture
async def seeded_documents(
    projection_session_factory: async_sessionmaker[AsyncSession],
) -> SeededFixture:
    base_time = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    sql_null_doc_id = UUID("00000000-0000-0000-0000-000000000001")
    json_null_doc_id = UUID("00000000-0000-0000-0000-000000000002")
    json_value_doc_id = UUID("00000000-0000-0000-0000-000000000003")
    alice_private_doc_id = UUID("00000000-0000-0000-0000-000000000004")
    bob_private_doc_id = UUID("00000000-0000-0000-0000-000000000005")
    other_org_doc_id = UUID("00000000-0000-0000-0000-000000000006")
    tie_doc_ids = tuple(UUID(f"00000000-0000-0000-0000-00000000010{i}") for i in range(4))
    filler_ids = tuple(uuid4() for _ in range(18))

    wide_body = "x" * 4096
    wide_audit: dict[str, Any] = {"events": [f"step-{i}" for i in range(40)], "actor": USER_ALICE}

    rows: list[dict[str, Any]] = [
        {
            "id": sql_null_doc_id,
            "organization_id": ORG_A,
            "owner_id": USER_ALICE,
            "visibility": "org",
            "title": "Doc SQL NULL",
            "priority": 1,
            "summary": None,
            "payload": null(),
            "large_body": wide_body,
            "audit_blob": wide_audit,
            "created_at": base_time,
            "updated_at": base_time,
        },
        {
            "id": json_null_doc_id,
            "organization_id": ORG_A,
            "owner_id": USER_ALICE,
            "visibility": "org",
            "title": "Doc JSON null",
            "priority": 2,
            "summary": "has json null",
            "payload": None,
            "large_body": wide_body,
            "audit_blob": wide_audit,
            "created_at": base_time,
            "updated_at": base_time + timedelta(seconds=1),
        },
        {
            "id": json_value_doc_id,
            "organization_id": ORG_A,
            "owner_id": USER_ALICE,
            "visibility": "org",
            "title": "Doc JSON object",
            "priority": 3,
            "summary": "has nested null member",
            "payload": {"note": None, "tags": ["a", "b"]},
            "large_body": wide_body,
            "audit_blob": wide_audit,
            "created_at": base_time,
            "updated_at": base_time + timedelta(seconds=2),
        },
        {
            "id": alice_private_doc_id,
            "organization_id": ORG_A,
            "owner_id": USER_ALICE,
            "visibility": "private",
            "title": "Alice Private",
            "priority": 4,
            "summary": "alice only",
            "payload": {"scope": "private"},
            "large_body": wide_body,
            "audit_blob": wide_audit,
            "created_at": base_time,
            "updated_at": base_time + timedelta(seconds=3),
        },
        {
            "id": bob_private_doc_id,
            "organization_id": ORG_A,
            "owner_id": USER_BOB,
            "visibility": "private",
            "title": "Bob Private",
            "priority": 5,
            "summary": "bob only",
            "payload": {"scope": "private"},
            "large_body": wide_body,
            "audit_blob": wide_audit,
            "created_at": base_time,
            "updated_at": base_time + timedelta(seconds=4),
        },
        {
            "id": other_org_doc_id,
            "organization_id": ORG_B,
            "owner_id": USER_ALICE,
            "visibility": "org",
            "title": "Other Org",
            "priority": 1,
            "summary": "other org",
            "payload": {"org": "b"},
            "large_body": wide_body,
            "audit_blob": wide_audit,
            "created_at": base_time,
            "updated_at": base_time + timedelta(seconds=5),
        },
    ]

    for idx, tie_id in enumerate(tie_doc_ids):
        rows.append(
            {
                "id": tie_id,
                "organization_id": ORG_A,
                "owner_id": USER_ALICE,
                "visibility": "org",
                "title": f"Tie Doc {idx}",
                "priority": 10,
                "summary": f"tie-{idx}",
                "payload": {"tieIndex": idx},
                "large_body": wide_body,
                "audit_blob": wide_audit,
                "created_at": base_time,
                "updated_at": base_time + timedelta(seconds=10 + idx),
            }
        )

    for idx, filler_id in enumerate(filler_ids):
        rows.append(
            {
                "id": filler_id,
                "organization_id": ORG_A,
                "owner_id": USER_ALICE,
                "visibility": "org",
                "title": f"Filler Doc {idx}",
                "priority": 20 + idx,
                "summary": None,
                "payload": {"filler": idx},
                "large_body": wide_body,
                "audit_blob": wide_audit,
                "created_at": base_time,
                "updated_at": base_time + timedelta(seconds=20 + idx),
            }
        )

    async with projection_session_factory() as session:
        await session.execute(delete(DocumentTag))
        await session.execute(delete(DocumentMetadata))
        await session.execute(delete(DocumentRecord))
        await session.execute(insert(DocumentRecord), rows)
        await session.execute(
            insert(DocumentMetadata),
            [
                {
                    "id": uuid4(),
                    "document_id": sql_null_doc_id,
                    "display_badge": "featured",
                    "internal_notes": "sensitive-internal-note",
                },
                {
                    "id": uuid4(),
                    "document_id": json_value_doc_id,
                    "display_badge": None,
                    "internal_notes": "second-internal-note",
                },
            ],
        )
        await session.execute(
            insert(DocumentTag),
            [
                {"id": uuid4(), "document_id": sql_null_doc_id, "tag": "alpha"},
                {"id": uuid4(), "document_id": sql_null_doc_id, "tag": "beta"},
                {"id": uuid4(), "document_id": json_null_doc_id, "tag": "gamma"},
            ],
        )
        await session.commit()

    return SeededFixture(
        sql_null_doc_id=sql_null_doc_id,
        json_null_doc_id=json_null_doc_id,
        json_value_doc_id=json_value_doc_id,
        alice_private_doc_id=alice_private_doc_id,
        bob_private_doc_id=bob_private_doc_id,
        other_org_doc_id=other_org_doc_id,
        tie_doc_ids=tie_doc_ids,
        total_alice_visible=4 + len(tie_doc_ids) + len(filler_ids),
    )


async def test_list_and_detail_minimal_projection_preserves_contract_and_metadata(
    projection_session_factory: async_sessionmaker[AsyncSession],
    seeded_documents: SeededFixture,
) -> None:
    kernel_before = snapshot_metadata(KernelBase.metadata)
    brownfield_before = snapshot_metadata(BrownfieldBase.metadata)

    orm_reader = OrmDocumentReader()
    projected_reader = ProjectedDocumentReader()

    async with projection_session_factory() as session:
        with pytest.raises(HttpProblem) as list_denied:
            await projected_reader.list_documents(session, NO_PERMISSION_SCOPE)
        assert list_denied.value.status == 403
        assert list_denied.value.code == "auth.permission_denied"

        with pytest.raises(HttpProblem) as detail_denied:
            await projected_reader.get_document(
                session, NO_PERMISSION_SCOPE, seeded_documents.sql_null_doc_id
            )
        assert detail_denied.value.status == 403

        empty_scope = ReadScope(
            organization_id=uuid4(),
            user_id=USER_ALICE,
            permissions=frozenset({"document:read"}),
        )
        empty_page = await projected_reader.list_documents(session, empty_scope)
        assert empty_page.to_wire() == {"total": 0, "offset": 0, "limit": 20, "items": []}

        for forbidden_id in (
            seeded_documents.bob_private_doc_id,
            seeded_documents.other_org_doc_id,
            uuid4(),
        ):
            with pytest.raises(DocumentNotFoundError):
                await orm_reader.get_document(session, READ_SCOPE_ALICE, forbidden_id)
            with pytest.raises(DocumentNotFoundError):
                await projected_reader.get_document(session, READ_SCOPE_ALICE, forbidden_id)

        orm_page = await orm_reader.list_documents(
            session, READ_SCOPE_ALICE, offset=0, limit=5, sort_by="priority"
        )
        projected_page = await projected_reader.list_documents(
            session, READ_SCOPE_ALICE, offset=0, limit=5, sort_by="priority"
        )
        assert projected_page.total == seeded_documents.total_alice_visible
        assert projected_page.to_wire() == orm_page.to_wire()

        for target_id in (
            seeded_documents.sql_null_doc_id,
            seeded_documents.alice_private_doc_id,
            seeded_documents.json_value_doc_id,
        ):
            orm_detail = await orm_reader.get_document(session, READ_SCOPE_ALICE, target_id)
            projected_detail = await projected_reader.get_document(
                session, READ_SCOPE_ALICE, target_id
            )
            assert projected_detail.to_wire() == orm_detail.to_wire()
            assert "internalNotes" not in projected_detail.to_wire()
            assert "auditBlob" not in projected_detail.to_wire()

    assert snapshot_metadata(KernelBase.metadata) == kernel_before
    assert snapshot_metadata(BrownfieldBase.metadata) == brownfield_before


async def test_projection_preserves_sql_null_and_json_null_distinction(
    projection_session_factory: async_sessionmaker[AsyncSession],
    seeded_documents: SeededFixture,
) -> None:
    projected_reader = ProjectedDocumentReader()
    async with projection_session_factory() as session:
        page = await projected_reader.list_documents(
            session, READ_SCOPE_ALICE, offset=0, limit=3, sort_by="priority"
        )
        items_by_id = {item.id: item.to_wire() for item in page.items}
        assert items_by_id[seeded_documents.sql_null_doc_id]["payloadState"] == "sql_null"
        assert items_by_id[seeded_documents.sql_null_doc_id]["payload"] is None
        assert items_by_id[seeded_documents.json_null_doc_id]["payloadState"] == "json_null"
        assert items_by_id[seeded_documents.json_null_doc_id]["payload"] is None
        assert items_by_id[seeded_documents.json_value_doc_id]["payloadState"] == "value"
        assert items_by_id[seeded_documents.json_value_doc_id]["payload"] == {
            "note": None,
            "tags": ["a", "b"],
        }

        sql_detail = await projected_reader.get_document(
            session, READ_SCOPE_ALICE, seeded_documents.sql_null_doc_id
        )
        json_detail = await projected_reader.get_document(
            session, READ_SCOPE_ALICE, seeded_documents.json_null_doc_id
        )
        assert sql_detail.to_wire()["payloadState"] == "sql_null"
        assert json_detail.to_wire()["payloadState"] == "json_null"


async def test_tie_value_ordering_and_pagination_compatibility(
    projection_session_factory: async_sessionmaker[AsyncSession],
    seeded_documents: SeededFixture,
) -> None:
    orm_reader = OrmDocumentReader()
    projected_reader = ProjectedDocumentReader()

    async with projection_session_factory() as session:
        with pytest.raises(InvalidSortFieldError):
            await projected_reader.list_documents(session, READ_SCOPE_ALICE, sort_by="secret")

        page_one = await projected_reader.list_documents(
            session, READ_SCOPE_ALICE, offset=4, limit=2, sort_by="priority"
        )
        page_two = await projected_reader.list_documents(
            session, READ_SCOPE_ALICE, offset=6, limit=2, sort_by="priority"
        )
        combined_tie_ids = tuple(item.id for item in (*page_one.items, *page_two.items))
        assert combined_tie_ids == seeded_documents.tie_doc_ids

        # Simulate undefined legacy tie ordering and confirm tie-group compatibility oracle.
        legacy_full = await orm_reader.list_documents(
            session,
            READ_SCOPE_ALICE,
            offset=4,
            limit=4,
            sort_by="priority",
            deterministic_tie_break=False,
        )
        projected_full = await projected_reader.list_documents(
            session, READ_SCOPE_ALICE, offset=4, limit=4, sort_by="priority"
        )
        reversed_tie_view = list(reversed(legacy_full.items))
        assert_tie_compatible_page_equivalence(
            reversed_tie_view, projected_full.items, lambda item: item.priority
        )
        with pytest.raises(AssertionError):
            assert_tie_compatible_page_equivalence(
                reversed_tie_view[:-1], projected_full.items, lambda item: item.priority
            )


async def test_cross_statement_update_exposes_identity_map_vs_snapshot_semantics(
    projection_session_factory: async_sessionmaker[AsyncSession],
    seeded_documents: SeededFixture,
) -> None:
    orm_reader = OrmDocumentReader()
    projected_reader = ProjectedDocumentReader()
    target_id = seeded_documents.json_value_doc_id

    async def concurrent_commit(new_title: str) -> None:
        async with projection_session_factory() as writer_session:
            await writer_session.execute(
                text("UPDATE brownfield_document SET title = :title WHERE id = :id"),
                {"title": new_title, "id": target_id},
            )
            await writer_session.commit()

    # 1. ORM identity map in same Session returns stale cached title on second statement.
    async with projection_session_factory() as session:
        first_orm, second_orm = await orm_reader.read_twice_in_same_session(
            session,
            READ_SCOPE_ALICE,
            target_id,
            lambda: concurrent_commit("Updated Once"),
        )
        assert first_orm == "Doc JSON object"
        assert second_orm == "Doc JSON object"

    # 2. Scalar projection under READ COMMITTED observes the committed update on statement 2.
    async with projection_session_factory() as session:
        first_rc, second_rc = await projected_reader.read_twice_read_committed(
            session,
            READ_SCOPE_ALICE,
            target_id,
            lambda: concurrent_commit("Updated Twice"),
        )
        assert first_rc == "Updated Once"
        assert second_rc == "Updated Twice"

    # 3. Explicit DTO snapshot preserves the first-read view across steps.
    async with projection_session_factory() as session:
        snap_1, snap_2 = await projected_reader.read_twice_with_explicit_snapshot(
            session,
            READ_SCOPE_ALICE,
            target_id,
            lambda: concurrent_commit("Updated Thrice"),
        )
        assert snap_1.title == "Updated Twice"
        assert snap_2.title == "Updated Twice"

    # 4. PostgreSQL REPEATABLE READ snapshot keeps both SQL statements on the initial snapshot.
    first_rr, second_rr = await projected_reader.read_twice_repeatable_read(
        projection_session_factory,
        READ_SCOPE_ALICE,
        target_id,
        lambda: concurrent_commit("Updated Fourth"),
    )
    assert first_rr == "Updated Thrice"
    assert second_rr == "Updated Thrice"


async def test_external_io_runs_after_db_connection_release_with_timeout(
    projection_engine: AsyncEngine,
    projection_session_factory: async_sessionmaker[AsyncSession],
    seeded_documents: SeededFixture,
) -> None:
    projected_reader = ProjectedDocumentReader()
    observed_checkedout: list[int] = []

    async def enrich_ok(detail: Any) -> str:
        if isinstance(projection_engine.pool, QueuePool):
            observed_checkedout.append(projection_engine.pool.checkedout())
        return f"enriched:{detail.title}"

    detail, enriched = await get_document_with_external_enrichment(
        projection_session_factory,
        projected_reader,
        READ_SCOPE_ALICE,
        seeded_documents.sql_null_doc_id,
        enrich_ok,
        timeout_seconds=1.0,
    )
    assert detail.title == "Doc SQL NULL"
    assert enriched == "enriched:Doc SQL NULL"
    assert observed_checkedout == [0]

    async def enrich_slow(_detail: Any) -> str:
        if isinstance(projection_engine.pool, QueuePool):
            observed_checkedout.append(projection_engine.pool.checkedout())
        await asyncio.sleep(0.2)
        return "never"

    with pytest.raises(TimeoutError):
        await get_document_with_external_enrichment(
            projection_session_factory,
            projected_reader,
            READ_SCOPE_ALICE,
            seeded_documents.sql_null_doc_id,
            enrich_slow,
            timeout_seconds=0.02,
        )
    assert observed_checkedout == [0, 0]


async def test_sql_diagnostics_records_binds_counts_values_and_orm_load_events(
    projection_engine: AsyncEngine,
    projection_session_factory: async_sessionmaker[AsyncSession],
    seeded_documents: SeededFixture,
) -> None:
    orm_reader = OrmDocumentReader()
    projected_reader = ProjectedDocumentReader()

    with SqlProbe(projection_engine) as orm_probe:
        async with projection_session_factory() as session:
            await orm_reader.list_documents(session, READ_SCOPE_ALICE, offset=0, limit=5)

    with SqlProbe(projection_engine) as proj_probe:
        async with projection_session_factory() as session:
            await projected_reader.list_documents(session, READ_SCOPE_ALICE, offset=0, limit=5)

    assert not has_active_sql_probes(projection_engine)

    orm_summary = orm_probe.summary
    proj_summary = proj_probe.summary
    assert orm_summary.statement_count == 2
    assert proj_summary.statement_count == 2
    assert orm_summary.orm_load_events == 7
    assert proj_summary.orm_load_events == 0
    assert proj_summary.total_rows == 1 + 5
    assert proj_summary.total_values < orm_summary.total_values

    count_trace, page_trace = proj_summary.statements
    assert "LEFT OUTER JOIN" not in count_trace.sql
    assert count_trace.row_count == 1
    assert page_trace.row_count == 5
    assert page_trace.column_count == 9
    assert page_trace.value_count == 45
    assert ORG_A in page_trace.parameters

    # F-4 regression pin: Connection-bound AsyncSession must also record loaded_as_persistent.
    async with projection_engine.connect() as conn:
        async with AsyncSession(bind=conn) as conn_session:
            with SqlProbe(projection_engine) as conn_probe:
                await conn_session.execute(
                    select(DocumentRecord).where(
                        DocumentRecord.id == seeded_documents.sql_null_doc_id
                    )
                )
            assert conn_probe.summary.orm_load_events == 1
        await conn.rollback()


@pytest.mark.usefixtures("seeded_documents")
async def test_explain_analyze_and_join_omission_precondition(
    projection_engine: AsyncEngine,
    projection_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    assert can_omit_left_join_for_count(
        BrownfieldBase.metadata, DocumentMetadata.__tablename__, "document_id"
    )
    assert not can_omit_left_join_for_count(
        BrownfieldBase.metadata, DocumentTag.__tablename__, "document_id"
    )

    async with projection_session_factory() as session:
        tx_outcomes: list[str] = []

        def on_commit(_sync_session: object) -> None:
            tx_outcomes.append("commit")

        def on_rollback(_sync_session: object) -> None:
            tx_outcomes.append("rollback")

        event.listen(session.sync_session, "after_commit", on_commit)
        event.listen(session.sync_session, "after_rollback", on_rollback)
        try:
            legacy_count_plan = await explain_analyze(
                session, build_legacy_count_statement(READ_SCOPE_ALICE)
            )
            projected_count_plan = await explain_analyze(
                session, build_projected_count_statement(READ_SCOPE_ALICE)
            )
            non_unique_tag_count_plan = await explain_analyze(
                session,
                select(func.count(DocumentRecord.id))
                .select_from(DocumentRecord)
                .outerjoin(DocumentTag, DocumentTag.document_id == DocumentRecord.id)
                .where(
                    DocumentRecord.organization_id == ORG_A,
                    (DocumentRecord.visibility == "org") | (DocumentRecord.owner_id == USER_ALICE),
                ),
            )
            page_plan = await explain_analyze(
                session,
                build_projected_list_statement(READ_SCOPE_ALICE, offset=0, limit=5),
            )
        finally:
            event.remove(session.sync_session, "after_commit", on_commit)
            event.remove(session.sync_session, "after_rollback", on_rollback)
        assert not session.in_transaction()
        assert tx_outcomes == ["rollback", "rollback", "rollback", "rollback"]

        # F-11 & F-12 pins: active transaction uses SAVEPOINT / ROLLBACK TO SAVEPOINT and
        # keeps the outer transaction alive even if EXPLAIN ANALYZE fails.
        with SqlProbe(projection_engine) as savepoint_probe:
            async with session.begin():
                savepoint_plan = await explain_analyze(
                    session, build_projected_count_statement(READ_SCOPE_ALICE)
                )
                assert session.in_transaction()
                assert savepoint_plan.root_actual_rows == 1
                with pytest.raises(DBAPIError):
                    await explain_analyze(
                        session,
                        select(DocumentRecord.id).where(text("1 / 0 = 1")),
                    )
                assert (await session.execute(select(literal(42)))).scalar_one() == 42
        assert not session.in_transaction()
        savepoint_sqls = [trace.sql for trace in savepoint_probe.summary.statements]
        assert any(sql.startswith("SAVEPOINT ") for sql in savepoint_sqls)
        assert any(sql.startswith("ROLLBACK TO SAVEPOINT ") for sql in savepoint_sqls)
        assert not any(sql.startswith("RELEASE SAVEPOINT ") for sql in savepoint_sqls)

        assert legacy_count_plan.root_actual_rows == 1
        assert projected_count_plan.root_actual_rows == 1
        assert not any(
            node.relation_name == DocumentMetadata.__tablename__
            for node in projected_count_plan.nodes
        )
        assert any(
            node.relation_name == DocumentTag.__tablename__
            for node in non_unique_tag_count_plan.nodes
        )
        assert any(node.relation_name == DocumentMetadata.__tablename__ for node in page_plan.nodes)
        meta_node = next(
            node for node in page_plan.nodes if node.relation_name == DocumentMetadata.__tablename__
        )
        assert meta_node.intermediate_rows == 2
        assert page_plan.root_actual_rows == 5
        assert page_plan.total_intermediate_rows >= 5
        assert page_plan.total_loops >= 1
        assert page_plan.total_shared_hit_blocks == page_plan.nodes[0].shared_hit_blocks
        assert page_plan.total_shared_read_blocks == page_plan.nodes[0].shared_read_blocks

        # F-1 & F-2 pins: fractional Actual Rows * Loops and cumulative root buffer totals.
        parsed_explain = parse_explain_payload(
            [
                {
                    "Plan": {
                        "Node Type": "Nested Loop",
                        "Actual Rows": 5.0,
                        "Actual Loops": 1,
                        "Shared Hit Blocks": 9,
                        "Shared Read Blocks": 2,
                        "Plans": [
                            {
                                "Node Type": "Index Scan",
                                "Relation Name": "brownfield_document_meta",
                                "Actual Rows": 0.4,
                                "Actual Loops": 5,
                                "Shared Hit Blocks": 9,
                                "Shared Read Blocks": 2,
                            }
                        ],
                    }
                }
            ]
        )
        assert parsed_explain.nodes[1].intermediate_rows == 2
        assert parsed_explain.total_intermediate_rows == 7
        assert (
            parsed_explain.total_shared_hit_blocks,
            parsed_explain.total_shared_read_blocks,
        ) == (9, 2)

        # F-3 & F-6 regression pins: partial, expression, composite, and missing index rules.
        meta_check = MetaData()
        pk_table = Table(
            "pk_child",
            meta_check,
            Column("document_id", Integer, primary_key=True),
        )
        assert can_omit_left_join_for_count(meta_check, pk_table.name, "document_id")

        plain_idx_table = Table(
            "plain_idx_child",
            meta_check,
            Column("id", Integer, primary_key=True),
            Column("document_id", Integer),
        )
        Index("ix_plain_doc", plain_idx_table.c.document_id, unique=True)
        assert can_omit_left_join_for_count(meta_check, plain_idx_table.name, "document_id")

        partial_idx_table = Table(
            "partial_idx_child",
            meta_check,
            Column("id", Integer, primary_key=True),
            Column("document_id", Integer),
            Column("active", Integer),
        )
        Index(
            "ix_partial_doc",
            partial_idx_table.c.document_id,
            unique=True,
            postgresql_where=partial_idx_table.c.active == 1,
        )
        assert not can_omit_left_join_for_count(meta_check, partial_idx_table.name, "document_id")

        expr_idx_table = Table(
            "expr_idx_child",
            meta_check,
            Column("id", Integer, primary_key=True),
            Column("document_id", Integer),
        )
        Index(
            "ix_expr_doc",
            case((expr_idx_table.c.document_id > 0, expr_idx_table.c.document_id)),
            unique=True,
        )
        assert not can_omit_left_join_for_count(meta_check, expr_idx_table.name, "document_id")

        composite_uq_table = Table(
            "composite_uq_child",
            meta_check,
            Column("id", Integer, primary_key=True),
            Column("document_id", Integer),
            Column("tag", Integer),
            UniqueConstraint("document_id", "tag", name="uq_comp"),
        )
        assert not can_omit_left_join_for_count(meta_check, composite_uq_table.name, "document_id")
        assert not can_omit_left_join_for_count(meta_check, "nonexistent", "document_id")
        assert not can_omit_left_join_for_count(meta_check, pk_table.name, "missing_col")

        with pytest.raises(TypeError):
            ExplainAnalyze(cast(Any, text("SELECT 1")))

        # Prove omitting LEFT JOIN on non-unique DocumentTag would change row cardinality.
        unjoined_total = int(
            (await session.execute(build_projected_count_statement(READ_SCOPE_ALICE))).scalar_one()
        )
        tag_joined_rows = (
            (
                await session.execute(
                    select(DocumentRecord.id)
                    .outerjoin(DocumentTag, DocumentTag.document_id == DocumentRecord.id)
                    .where(
                        DocumentRecord.organization_id == ORG_A,
                        (DocumentRecord.visibility == "org")
                        | (DocumentRecord.owner_id == USER_ALICE),
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(tag_joined_rows) > unjoined_total


async def test_benchmark_separates_probed_diagnostics_from_unprobed_aa_and_ab_rounds(
    projection_engine: AsyncEngine,
    projection_session_factory: async_sessionmaker[AsyncSession],
    seeded_documents: SeededFixture,
) -> None:
    orm_reader = OrmDocumentReader()
    projected_reader = ProjectedDocumentReader()
    baseline_probe_states: list[bool] = []
    candidate_probe_states: list[bool] = []

    async def baseline_op(session: AsyncSession) -> object:
        baseline_probe_states.append(has_active_sql_probes(projection_engine))
        return await orm_reader.list_documents(session, READ_SCOPE_ALICE, offset=0, limit=10)

    async def candidate_op(session: AsyncSession) -> object:
        candidate_probe_states.append(has_active_sql_probes(projection_engine))
        return await projected_reader.list_documents(session, READ_SCOPE_ALICE, offset=0, limit=10)

    async def control_op(session: AsyncSession) -> object:
        return await orm_reader.get_document(
            session, READ_SCOPE_ALICE, seeded_documents.json_value_doc_id
        )

    config = BenchmarkConfig(
        dataset_size=seeded_documents.total_alice_visible,
        concurrency=2,
        warmup_iterations=1,
        samples_per_round=4,
        rounds=4,
        max_regression_ratio=5.0,
    )
    report = await run_benchmark(
        projection_engine,
        projection_session_factory,
        config=config,
        baseline_op=baseline_op,
        candidate_op=candidate_op,
        control_op=control_op,
    )

    assert not has_active_sql_probes(projection_engine)
    # Only the first call (probed diagnostic) sees active probes; warmup and A/A + A/B are unprobed.
    assert baseline_probe_states[0] is True
    assert all(state is False for state in baseline_probe_states[1:])
    assert candidate_probe_states[0] is True
    assert all(state is False for state in candidate_probe_states[1:])
    assert report.diagnostics_baseline.orm_load_events >= 10
    assert report.diagnostics_candidate.orm_load_events == 0
    assert len(report.aa_rounds) == 8
    assert len(report.ab_rounds) == 8
    assert len(report.control_rounds) == 4
    assert [r.execution_order for r in report.control_rounds] == ["AB", "BA", "AB", "BA"]
    assert report.threshold_ratio == 5.0
    for round_metric in (*report.aa_rounds, *report.ab_rounds, *report.control_rounds):
        assert round_metric.sample_count == 4
        assert round_metric.error_rate == 0.0
        assert len(round_metric.raw_latencies_ms) == 4
        assert round_metric.p50_ms <= round_metric.p95_ms <= round_metric.p99_ms


async def test_benchmark_preserves_raw_thresholds_errors_and_regressions(
    projection_engine: AsyncEngine,
    projection_session_factory: async_sessionmaker[AsyncSession],
    seeded_documents: SeededFixture,
) -> None:
    projected_reader = ProjectedDocumentReader()

    async def fast_op(session: AsyncSession) -> object:
        return await projected_reader.list_documents(session, READ_SCOPE_ALICE, offset=0, limit=5)

    async def regressed_op(session: AsyncSession) -> object:
        await asyncio.sleep(0.025)
        return await projected_reader.list_documents(session, READ_SCOPE_ALICE, offset=0, limit=5)

    regression_report = await run_benchmark(
        projection_engine,
        projection_session_factory,
        config=BenchmarkConfig(
            dataset_size=seeded_documents.total_alice_visible,
            concurrency=1,
            warmup_iterations=0,
            samples_per_round=2,
            rounds=2,
            max_regression_ratio=1.2,
        ),
        baseline_op=fast_op,
        candidate_op=regressed_op,
        control_op=fast_op,
    )
    assert regression_report.threshold_ratio == 1.2
    assert regression_report.observed_ratio > 1.2
    assert regression_report.regression_detected is True

    candidate_calls = 0

    async def failing_candidate(session: AsyncSession) -> object:
        nonlocal candidate_calls
        candidate_calls += 1
        if candidate_calls == 1:
            return await projected_reader.list_documents(
                session, READ_SCOPE_ALICE, offset=0, limit=5
            )
        raise RuntimeError("synthetic failure")

    error_report = await run_benchmark(
        projection_engine,
        projection_session_factory,
        config=BenchmarkConfig(
            dataset_size=seeded_documents.total_alice_visible,
            concurrency=1,
            warmup_iterations=0,
            samples_per_round=2,
            rounds=2,
            max_regression_ratio=2.0,
        ),
        baseline_op=fast_op,
        candidate_op=failing_candidate,
        control_op=fast_op,
    )
    candidate_rounds = [r for r in error_report.ab_rounds if r.variant == "candidate"]
    assert all(r.error_count == 2 and r.error_rate == 1.0 for r in candidate_rounds)
    assert error_report.regression_detected is True

    # F-6 negative pins: invalid BenchmarkConfig and concurrency exceeding engine pool capacity.
    with pytest.raises(ValueError, match="rounds"):
        BenchmarkConfig(
            dataset_size=10,
            concurrency=1,
            warmup_iterations=0,
            samples_per_round=1,
            rounds=1,
            max_regression_ratio=1.5,
        )
    with pytest.raises(ValueError, match="concurrency"):
        BenchmarkConfig(
            dataset_size=10,
            concurrency=0,
            warmup_iterations=0,
            samples_per_round=1,
            rounds=2,
            max_regression_ratio=1.5,
        )
    with pytest.raises(ValueError, match="max_regression_ratio"):
        BenchmarkConfig(
            dataset_size=10,
            concurrency=1,
            warmup_iterations=0,
            samples_per_round=1,
            rounds=2,
            max_regression_ratio=0.0,
        )
    with pytest.raises(ValueError, match="pool capacity"):
        await run_benchmark(
            projection_engine,
            projection_session_factory,
            config=BenchmarkConfig(
                dataset_size=seeded_documents.total_alice_visible,
                concurrency=99,
                warmup_iterations=0,
                samples_per_round=1,
                rounds=2,
                max_regression_ratio=2.0,
            ),
            baseline_op=fast_op,
            candidate_op=fast_op,
            control_op=fast_op,
        )

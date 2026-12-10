import json
from collections.abc import Callable, Mapping, Sequence
from contextlib import ExitStack
from dataclasses import dataclass, field
from types import TracebackType
from typing import Any, Self, cast
from weakref import WeakKeyDictionary

from sqlalchemy import Select, event
from sqlalchemy.engine import Engine
from sqlalchemy.exc import UnboundExecutionError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session
from sqlalchemy.sql import Executable
from sqlalchemy.sql.compiler import SQLCompiler
from sqlalchemy.sql.elements import ClauseElement

_ACTIVE_CURSOR_PROBES: WeakKeyDictionary[Engine, set[Callable[..., Any]]] = WeakKeyDictionary()


def _normalized_parameters(parameters: object) -> object:
    if isinstance(parameters, Mapping):
        mapping = cast(Mapping[object, object], parameters)
        return {str(k): v for k, v in mapping.items()}
    if isinstance(parameters, Sequence) and not isinstance(parameters, str | bytes | bytearray):
        seq = cast(Sequence[object], parameters)
        return tuple(_normalized_parameters(item) for item in seq)
    return parameters


@dataclass(frozen=True, slots=True)
class StatementTrace:
    sql: str
    parameters: Any
    row_count: int
    column_count: int
    value_count: int


@dataclass(slots=True)
class SqlDiagnosticsSummary:
    statements: list[StatementTrace] = field(default_factory=list[StatementTrace])
    orm_load_events: int = 0

    @property
    def statement_count(self) -> int:
        return len(self.statements)

    @property
    def total_rows(self) -> int:
        return sum(trace.row_count for trace in self.statements)

    @property
    def total_values(self) -> int:
        return sum(trace.value_count for trace in self.statements)


def has_active_sql_probes(engine: AsyncEngine) -> bool:
    """Return True if any ``SqlProbe`` callback is attached to ``engine``."""
    sync_engine = engine.sync_engine
    callbacks = _ACTIVE_CURSOR_PROBES.get(sync_engine)
    if not callbacks:
        return False
    return any(event.contains(sync_engine, "after_cursor_execute", cb) for cb in callbacks)


class SqlProbe:
    """Context manager recording real SQL statements, binds, row/value counts, and ORM loads."""

    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine
        self._stack = ExitStack()
        self.summary = SqlDiagnosticsSummary()

    def __enter__(self) -> Self:
        sync_engine = self._engine.sync_engine

        def on_after_cursor_execute(
            _conn: Any,
            cursor: Any,
            statement: str,
            parameters: Any,
            _context: Any,
            _executemany: bool,
        ) -> None:
            raw_rowcount = getattr(cursor, "rowcount", 0)
            row_count = raw_rowcount if isinstance(raw_rowcount, int) and raw_rowcount > 0 else 0
            description = getattr(cursor, "description", None)
            column_count = len(description) if description else 0
            self.summary.statements.append(
                StatementTrace(
                    sql=statement,
                    parameters=_normalized_parameters(parameters),
                    row_count=row_count,
                    column_count=column_count,
                    value_count=row_count * column_count,
                )
            )

        def on_loaded_as_persistent(session: Session, instance: object) -> None:
            try:
                bind = session.get_bind(mapper=type(instance))
            except UnboundExecutionError:
                return
            if getattr(bind, "engine", bind) is sync_engine:
                self.summary.orm_load_events += 1

        try:
            active_set = _ACTIVE_CURSOR_PROBES.setdefault(sync_engine, set())
            event.listen(sync_engine, "after_cursor_execute", on_after_cursor_execute)
            active_set.add(on_after_cursor_execute)
            self._stack.callback(active_set.discard, on_after_cursor_execute)
            self._stack.callback(
                event.remove, sync_engine, "after_cursor_execute", on_after_cursor_execute
            )

            event.listen(Session, "loaded_as_persistent", on_loaded_as_persistent)
            self._stack.callback(
                event.remove, Session, "loaded_as_persistent", on_loaded_as_persistent
            )
        except BaseException:
            self._stack.close()
            raise
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self._stack.close()


class ExplainAnalyze(Executable, ClauseElement):
    """Parameterized PostgreSQL ``EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)`` statement."""

    inherit_cache = False

    def __init__(self, statement: ClauseElement) -> None:
        if not isinstance(statement, Select):
            raise TypeError(
                "ExplainAnalyze accepts read-only Select statements only, "
                f"got {type(statement).__name__}"
            )
        self.element: Select[Any] = cast(Select[Any], statement)


@compiles(ExplainAnalyze, "postgresql")
def _compile_explain_analyze(
    element: ExplainAnalyze,
    compiler: SQLCompiler,
    **kw: Any,
) -> str:
    compiled_inner = compiler.process(element.element, **kw)
    return f"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) {compiled_inner}"


@dataclass(frozen=True, slots=True)
class ExplainNodeMetrics:
    node_type: str
    relation_name: str | None
    actual_rows: float
    actual_loops: int
    shared_hit_blocks: int
    shared_read_blocks: int

    @property
    def intermediate_rows(self) -> int:
        return round(self.actual_rows * self.actual_loops)


@dataclass(frozen=True, slots=True)
class ExplainSummary:
    planning_time_ms: float
    execution_time_ms: float
    root_actual_rows: int
    nodes: tuple[ExplainNodeMetrics, ...]

    @property
    def total_intermediate_rows(self) -> int:
        return sum(node.intermediate_rows for node in self.nodes)

    @property
    def total_loops(self) -> int:
        return sum(node.actual_loops for node in self.nodes)

    @property
    def total_shared_hit_blocks(self) -> int:
        # PostgreSQL EXPLAIN BUFFERS accumulates child block counts into each parent node.
        return self.nodes[0].shared_hit_blocks if self.nodes else 0

    @property
    def total_shared_read_blocks(self) -> int:
        return self.nodes[0].shared_read_blocks if self.nodes else 0


def _walk_plan_nodes(node: Mapping[str, Any], collected: list[ExplainNodeMetrics]) -> None:
    collected.append(
        ExplainNodeMetrics(
            node_type=str(node.get("Node Type", "")),
            relation_name=str(node["Relation Name"]) if "Relation Name" in node else None,
            actual_rows=float(node.get("Actual Rows", 0.0)),
            actual_loops=int(node.get("Actual Loops", 0)),
            shared_hit_blocks=int(node.get("Shared Hit Blocks", 0)),
            shared_read_blocks=int(node.get("Shared Read Blocks", 0)),
        )
    )
    children = node.get("Plans", [])
    if isinstance(children, list):
        for child in cast(list[object], children):
            if isinstance(child, Mapping):
                _walk_plan_nodes(cast(Mapping[str, Any], child), collected)


def parse_explain_payload(raw_payload: Any) -> ExplainSummary:
    payload: Any = json.loads(raw_payload) if isinstance(raw_payload, str) else raw_payload
    if not isinstance(payload, list) or not payload or not isinstance(payload[0], Mapping):
        raise ValueError(f"unexpected EXPLAIN JSON payload: {raw_payload!r}")
    root_envelope = cast(Mapping[str, Any], payload[0])
    plan_root = cast(Mapping[str, Any], root_envelope["Plan"])
    nodes: list[ExplainNodeMetrics] = []
    _walk_plan_nodes(plan_root, nodes)
    return ExplainSummary(
        planning_time_ms=float(root_envelope.get("Planning Time", 0.0)),
        execution_time_ms=float(root_envelope.get("Execution Time", 0.0)),
        root_actual_rows=round(
            float(plan_root.get("Actual Rows", 0.0)) * int(plan_root.get("Actual Loops", 1))
        ),
        nodes=tuple(nodes),
    )


async def explain_analyze(session: AsyncSession, statement: ClauseElement) -> ExplainSummary:
    """Execute parameterized ``EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)`` in a rolled-back tx."""
    explain_stmt = ExplainAnalyze(statement)
    if session.in_transaction():
        savepoint = await session.begin_nested()
        try:
            raw_payload = (await session.execute(explain_stmt)).scalar_one()
        finally:
            await savepoint.rollback()
    else:
        tx = await session.begin()
        try:
            raw_payload = (await session.execute(explain_stmt)).scalar_one()
        finally:
            await tx.rollback()
    return parse_explain_payload(raw_payload)

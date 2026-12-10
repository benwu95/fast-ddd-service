# Service-owned read projections over a brownfield schema

## When to use

Use this recipe only when a service must read tailored columns from an existing PostgreSQL schema
without changing shared ORM mappings or breaking existing authorization, ordering, pagination,
NULL, or serialization contracts.

1. **Read-only projection over existing schema.** The endpoint only reads existing tables; writes
   and aggregate lifecycle stay on existing paths or `references/workflows/aggregate.md`. Check:
   confirm the route's handler only reads data and compare `snapshot_metadata(metadata)` before
   and after adding projections. If the table needs new domain writes, follow
   `references/workflows/aggregate.md` (or `references/recipes/legacy-identity.md` when keeping
   legacy string/composite keys). If the database schema itself must be taken over first, apply
   `references/recipes/brownfield-migration.md`.
2. **Existing response, error, and authorization contracts must remain intact.** Check: capture
   live status codes, error shapes, permission guards, and camelCase/null JSON fields on a fixed
   fixture before swapping queries. To preserve FastAPI HTTP policy wrappers around routes, combine
   with `references/recipes/brownfield-http-policy.md`; for aggregate event audit logs, use
   `references/recipes/operation-history.md`.
3. **Same-SDK verification before production rollout.** Check: pin PostgreSQL major version, Python,
   SQLAlchemy, and `asyncpg` versions before running SQL diagnostics and A/A + A/B timing
   comparisons. Do not treat cross-version or probed timings as release evidence.

## Files to change

- `app/port/restful/<context>/<resource>_schemas.py` and `<resource>_router.py`: keep route
  authentication, permission checks (`ensure_permission(principal, permission)` from
  `fast_ddd_port.auth`), request bounds, and wire response schemas here. Import DTO types only
  from `app/adapter/controller/` (never from `app/adapter/repository/`, which `.importlinter`
  forbids). When the route keeps legacy FastAPI policy, install `SessionProvider(session_factory)`
  and `session_provider_scope(provider)` from `fast_ddd_adapter.session`, plus
  `unit_of_work_context(user=..., organization_id=..., trace_id=...)` from `fast_ddd.context`,
  in the HTTP entry wrapper per `references/recipes/brownfield-http-policy.md`; standard kernel
  routes rely on the middleware's unit-of-work scope.
- `app/adapter/controller/<context>/<resource>_commands.py` and `<resource>_controller.py`:
  place frozen read DTOs in `<resource>_commands.py` (matching
  `references/recipes/operation-history.md`) and wrap database reads in `execute(operation)` from
  `fast_ddd_adapter.controller` without recreating `SessionProvider` or `unit_of_work_context`
  inside the controller (which would overwrite `trace_id` and mask outer SAVEPOINTs). Run external
  I/O only after the outermost `execute(operation)` exits.
- `app/adapter/repository/<context>/<resource>_read_model.py`: define service-owned scalar
  `select(...)` projections, shared scope predicates, and `COUNT` JOIN-omission checks without
  mutating shared `Base.metadata`.
- Runnable PostgreSQL reference package in
  `references/example/tests/template/brownfield_read_projection` (`models.py`, `projections.py`,
  `diagnostics.py`, `benchmark.py`, and `test_read_projection.py`).

## Steps

1. **Preserve shared ORM metadata, layering, and scope predicates.** Define projections as explicit
   scalar `select(col1, col2, ...)` queries returning frozen dataclasses (DTOs) defined in
   `<resource>_commands.py`, never mutating shared ORM table definitions or relationships and never
   importing repository modules from `app/port/`. Share the exact tenant and visibility predicates
   (`organization_id` + owner/visibility rules) between the legacy ORM reader and the projected
   reader, and keep `ensure_permission(principal, permission)` in `app/port/` so 403 and
   indistinguishable 404 boundaries do not drift.
   (`SessionProvider` and `unit_of_work_context` remain owned by the HTTP/entry wrapper or test
   harness, never recreated inside controller methods.)
2. **Preserve SQL NULL vs JSON `null` and cross-statement snapshot semantics.** In `asyncpg`,
   SQL `NULL` and top-level JSONB `'null'::jsonb` both decode to Python `None`. Always select
   `col.is_(None)` and `func.jsonb_typeof(col)` alongside `col` whenever downstream serialization
   distinguishes SQL `NULL`, JSON `null`, and JSON objects containing `null` members. Also decide
   explicitly how repeated reads within one request behave: ORM identity maps in the same
   `Session` return stale cached rows across concurrent commits, scalar projections under
   `READ COMMITTED` observe committed updates on the second statement, and preserving the
   initial read requires either an explicit frozen DTO snapshot or
   `SET TRANSACTION ISOLATION LEVEL REPEATABLE READ` as the transaction's first statement.
3. **Define deterministic ordering and tie-compatible acceptance.** Append a unique tie-breaker
   (such as `id.asc()`) to every allowlisted `ORDER BY` clause so offset/limit pages never skip or
   duplicate tied rows. When the legacy query omitted a tie-breaker on equal sort keys, validate
   equivalence by tie-group (`assert_tie_compatible_page_equivalence`) rather than assuming an
   arbitrary legacy tie order.
4. **Verify `EXPLAIN ANALYZE` plans and `LEFT JOIN` omission preconditions.** Before omitting a
   `LEFT OUTER JOIN` from a `COUNT` query, verify the joined table has an unconditional unique
   constraint or unique index on the join key (`can_omit_left_join_for_count`). Never omit a join
   to a 1:N table (such as tags). Run parameterized `EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)`
   (`explain_analyze` inside a rolled-back savepoint on read-only `Select` statements) for both
   `COUNT` and page queries, inspecting actual rows, intermediate rows, loops, and buffer hits/reads.
5. **Release DB connections before external I/O.** Run database projection reads inside
   `execute(operation)` (`current_session_provider()`), assert that no session remains active once
   `execute(operation)` exits, and only then run external HTTP/cache I/O inside
   `asyncio.timeout(...)`.
6. **Separate probed SQL diagnostics from unprobed A/A and A/B timing.** Attach `SqlProbe(engine)`
   only during a dedicated diagnostic pass to record bound parameters, statement counts, returned
   rows and column-value counts, and `loaded_as_persistent` events (confirming scalar projections
   trigger 0 ORM load events). Detach all probes and verify `not has_active_sql_probes(engine)`
   before warmup and timed rounds. Run same-source/same-SDK A/A rounds first, then switch the
   single projection variable across interleaved rounds with reversed execution order (`AB`, `BA`)
   while keeping an unchanged control query, preserving raw latencies, sample counts, error rates,
   and original regression thresholds.

## Required tests

Run the reference suite from the root of the framework workspace:

```sh
uv run --frozen --package example-service pytest example/tests/template/brownfield_read_projection
```

Run the shipped copy from the root of a generated service with Docker running and its lock and
`pytest.ini` present:

```sh
make kernel-version
scratch=$(mktemp -d)
cp -R .agents/skills/fast-ddd/references/example/tests/template/brownfield_read_projection "$scratch/"
uv run --frozen python -m pytest -c pytest.ini "$scratch/brownfield_read_projection"
```

- `test_list_and_detail_minimal_projection_preserves_contract_and_metadata`: verifies 403/404,
  empty results, list and detail wire equivalence against the ORM baseline, and unchanged
  `KernelBase.metadata` / `BrownfieldBase.metadata` via `snapshot_metadata()`.
- `test_projection_preserves_sql_null_and_json_null_distinction`: verifies SQL `NULL`, JSON
  `'null'::jsonb`, and JSON objects with `null` members remain distinguishable in list and detail.
- `test_tie_value_ordering_and_pagination_compatibility`: verifies allowlisted sorting rejection,
  stable pagination across equal priority values, and tie-group compatibility checks.
- `test_cross_statement_update_exposes_identity_map_vs_snapshot_semantics`: contrasts same-session
  ORM identity map stale reads, scalar `READ COMMITTED` reads, explicit DTO snapshots, and
  PostgreSQL `REPEATABLE READ` snapshots under concurrent updates.
- `test_external_io_runs_after_db_connection_release_with_timeout`: asserts pool `checkedout() == 0`
  and inactive session provider during external enrichment and timeout enforcement.
- `test_sql_diagnostics_records_binds_counts_values_and_orm_load_events`: verifies bound
  parameters, statement count, returned rows/column-values, and `loaded_as_persistent` dropping
  from ORM load counts to 0.
- `test_explain_analyze_and_join_omission_precondition`: inspects `EXPLAIN ANALYZE` plans for
  `COUNT` and data pages, rejects `LEFT JOIN` omission on non-unique `DocumentTag`, and checks
  clean transaction closure.
- `test_benchmark_separates_probed_diagnostics_from_unprobed_aa_and_ab_rounds`: confirms SQL
  probes never run during warmup or timed A/A / A/B / control rounds and verifies reversed `AB`/`BA`
  order and per-round metrics.
- `test_benchmark_preserves_raw_thresholds_errors_and_regressions`: verifies injected latency
  regressions and sample failures trip `regression_detected` while preserving raw thresholds and
  error rates.

## Pitfalls

- Do not assume shrinking projected columns always improves latency: benchmark A/A first and
  interleave `AB`/`BA` unprobed runs before trusting a speedup or ignoring a regression.
- Do not call `create_engine()`'s built-in OTel listeners a test probe; track probe-owned callbacks
  explicitly so `has_active_sql_probes(engine)` stays accurate.
- Never hide or relax regression thresholds or strip failing samples from error rates.

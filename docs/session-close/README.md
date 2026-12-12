# Session close scheduling under PostgreSQL contention

In this run, every successful write returned its connection before close (3,200/3,200).
Shielding moved close into a child task. HTTP p95 fell in three of four same-key pairs,
rose in all four single-request pairs and varied elsewhere. These observations do not
establish a latency benefit or a cause. The [production provider](../../kernel/src/fast_ddd_adapter/session.py)
still awaits close directly.

## Reproduce

From the repository root with Docker, uv 0.13.1 and Python 3.13.12, run the short
[regression](../../kernel/tests/adapter/test_session_close.py) or explicitly select
the [experiment](../../kernel/tests/adapter/measure_session_close.py). Default pytest
discovery skips the experiment. Neither command asserts latency or lock frequency.

```sh
cd kernel
uv run --frozen --python 3.13.12 python -m pytest -q tests/adapter/test_session_close.py
out=$(mktemp -d)
uv run --frozen --python 3.13.12 python -m pytest -qs tests/adapter/measure_session_close.py > "$out/close.log" &&
  grep '^{' "$out/close.log" > "$out/close.jsonl" && echo "$out/close.jsonl"
```

To check fixture isolation, run the experiment immediately before a test that
expects an empty order table after rollback. Both should pass in the same pytest session.

```sh
uv run --frozen --python 3.13.12 python -m pytest -q tests/adapter/measure_session_close.py tests/adapter/test_persistence.py::test_only_outermost_scope_commits_and_exceptions_roll_back --tb=short
```

The first line of [results.jsonl](results.jsonl) identifies the environment. The fixture
starts a disposable `postgres:18` container (18.6 here) and applies Alembic heads.
The image tag can move. Compare modes in the same invocation. One writer pool
(size 10, overflow 0, pre-ping enabled) serves both modes. Setup, checks and the
observer use the fixture engine outside that pool.

[Each request](../../kernel/tests/adapter/session_close.py) sends an in-process
httpx2 ASGI POST, acquires a connection, increments one order version with UPDATE,
reads it with SELECT, commits and closes once. There is no network HTTP hop or
second close after hooks. The only mode switch wraps the close coroutine in a task
awaited through [asyncio.shield](https://docs.python.org/3/library/asyncio-task.html#shielding-from-cancellation).
Each batch waits for all requests before the next starts. After two warm-up batches
of 20 per mode, each cell starts at version zero and runs 100 requests. Odd rounds
start with direct, even rounds with shielded. Each key must return every committed
version from 1 through its write count exactly once, independent of arrival order.
The short test also checks actual per-request statement order and pool events.

## Recorded HTTP p95 in milliseconds

Each pair is direct / shielded in the same round, rounded to two decimals.
The JSON lines preserve execution order, sample counts and distributions.

| Load | Concurrent requests / keys | Round 1 | Round 2 | Round 3 | Round 4 |
|---|---:|---:|---:|---:|---:|
| single | 1 / 1 | 3.34 / 3.49 | 2.96 / 3.13 | 3.99 / 4.79 | 3.11 / 3.59 |
| hot | 10 / 1 | 13.19 / 13.00 | 12.98 / 12.72 | 13.80 / 14.78 | 15.76 / 13.20 |
| independent | 10 / 10 | 7.84 / 36.28 | 7.82 / 7.40 | 8.12 / 8.46 | 8.61 / 56.62 |
| pressure | 20 / 20 | 17.40 / 14.96 | 16.07 / 53.11 | 15.70 / 14.37 | 12.61 / 21.39 |

Client arrays give nearest-rank p50, p95, p99 and maximum in ms over `n` requests.
`http` covers the entire POST. `acquire` times session.connection() including pre-ping.
`update` and `select` time the SQLAlchemy cursor events, including driver and event
loop delays. `commit` and `close` cover the awaited calls, including scheduling.
Percentiles cannot be added. The observer and instrumentation also affect timing.
The table retains the high values in rounds 1, 2 and 4.

`peak_in_use` samples checked-out connections at checkout. `checkouts`, `checkins`
and `returned_before_close` each reached 100 in all 32 cells.
`child` counts closes running outside the request task (0/1,600 direct and
1,600/1,600 shielded). During 696/1,600 shielded close calls at least one other POST
completed, versus 0/1,600 direct. This marker counts affected calls, not event loop
turns. All 696 occurred on independent keys or under pool pressure.

## Server observations

A separate autocommit connection repeatedly queries
[pg_stat_activity](https://www.postgresql.org/docs/18/monitoring-stats.html#MONITORING-PG-STAT-ACTIVITY-VIEW)
for writer backends waiting on `Lock` in this database. `server.with_lock` counts
polls with at least one waiter. Same-key writes hit 927/1,293 direct polls and
958/1,340 shielded polls. The other loads had no hits. `max_waiters` is the largest
number seen in a poll. `events` counts backend observations by wait event, including
repeated sightings of the same wait. Polls can miss short waits. Counts do not give
server wait durations or identify the cause of HTTP tail latency.

## Cancellation boundaries

The regression suspends a real AsyncSession at method entry with an Event, then
cancels the request task. It tests these boundaries, leaving in-flight database
protocol cancellation and ambiguous commit outcomes outside the experiment.

| Suspended before | Checked out | Result seen by caller | Version | Hook sequence after reset |
|---|---:|---|---:|---|
| commit | 1 | original cancellation | 0 | rollback 1, 2 |
| rollback following a business failure | 1 | original business error | 0 | rollback 1, 2 |
| close following commit | 0 | original cancellation | 1 | after-commit 1, 2 |
| close following rollback | 0 | original business error | 0 | rollback 1, 2 |

When rollback is interrupted, real close releases the outstanding transaction.
When close itself is interrupted, the direct call stops at the gate. The shielded
child stays blocked while the provider resets and runs hooks. The test retains,
releases and awaits that child, then verifies no pending cleanup, zero writer
checkouts and the version on a separate connection. Shielding alone does not join
the child before hooks.

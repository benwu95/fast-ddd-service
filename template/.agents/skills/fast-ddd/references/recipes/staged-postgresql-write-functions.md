# Stage the rollout of a service-owned PostgreSQL write function

## When to use

Use this recipe when the old release writes existing tables directly and the new release will call a
function against the same tables during a rolling deploy. First identify the current migration
head, version table, rollback floor, runtime isolation level, and every SQL statement in the legacy
operation. Capture its scope predicates, bind types, statement order, returned values, trigger
effects, and commit-time errors. Use
`references/recipes/brownfield-migration.md` if the service still needs to take ownership of the
existing Alembic history.

The worked example is a `READ COMMITTED` inventory adjustment that updates one tenant-qualified
row and then reads that tenant's marker. Each tenant with stock has a marker, enforced by a foreign
key. The existing trigger increments the returned revision and inserts an audit row. A deferred
unique constraint can reject the outer commit after both statements have returned. Check your old
and new paths against your own isolation, scope, authorization, error, and retry contracts.

## Files to change

- Add a service-owned Alembic revision immediately after the current service head. Use
  `references/example/tests/template/write_function_rollout/migrations/versions/write_rollout_0002.py`
  for the function and grants. Its predecessor `write_rollout_0001.py` is the fixture's existing
  schema and guarded floor.
- Select the writer in the service's repository or adapter. In the controller, wrap the operation
  with `execute(operation)` from `fast_ddd_adapter.controller`. The entry wrapper's
  `SessionProvider` owns the transaction. Read its session with `current_session_provider()`
  from `fast_ddd_adapter.session` inside the operation, and pass that session to the writer.
  `references/example/tests/template/write_function_rollout/writers.py` shows both paths.
- Keep both paths in the adapter until the rollout and rollback window ends. Supply tenant scope
  from the authenticated service context and use the same operation and business key on both
  paths. `SECURITY INVOKER` checks database privileges. The service still owns business
  authorization and any existing tenant or row-level security policy.

## Steps

1. **Install before enabling.** Record the current revision and verify the target database has the
   expected PostgreSQL major version, migration head, tables, grants, and named constraints.
   Deploy the migrator that understands both revisions. With the function path disabled, run
   `uv run --frozen fast-ddd-alembic upgrade <function-revision>` with the service migrator
   credentials against the existing version table. Leave the current writer available.
   Create the schema-qualified function as the migrator using `SECURITY INVOKER VOLATILE`.
   In the same migration transaction, revoke `EXECUTE` from `PUBLIC` and grant it to the
   designated runtime role for the full signature. Supply the exact signature to `DROP FUNCTION`
   in the downgrade. The migration leaves existing tables and triggers in place. See the
   [PostgreSQL CREATE FUNCTION reference](https://www.postgresql.org/docs/18/sql-createfunction.html).
2. **Verify the actual login and call.** Use the deployment's runtime login and exact qualified
   signature. Verify owner, volatility and ACL through `pg_proc` and `to_regprocedure()`.
   Grant the required schema usage and underlying DML, reads and trigger side effects. In a
   disposable environment, prove that missing function `EXECUTE` and missing underlying
   `SELECT` both produce SQLSTATE `42501` and preserve data. Bind the example keys as
   `integer` and the delta as `bigint` through SQLAlchemy's asyncpg dialect. Confirm a valid
   value above `int4` and both matching and out-of-scope keys against committed rows.
3. **Enable one cohort at a time.** Keep the legacy path as the default until the migration and
   runtime smoke write pass. Select one writer per operation. Preserve `UPDATE ... RETURNING`
   followed by the marker read as distinct statements. PostgreSQL takes a fresh snapshot for
   each query in a PL/pgSQL `VOLATILE` function. Under `READ COMMITTED`, a peer commit before
   the marker read can become visible even after the caller's function statement has started.
   Keep commit and rollback in the original `SessionProvider`. Compare both directions of
   contention, same-tenant results, trigger effects, and commit errors as traffic shifts.
   See [Function volatility](https://www.postgresql.org/docs/18/xfunc-volatility.html) and
   [Transaction isolation](https://www.postgresql.org/docs/18/transaction-iso.html).
4. **Disable, drain, then downgrade.** Switch every process that can call the function back to
   direct writes, including workers and retries. Verify new requests use the direct path and
   wait for in-flight function calls and their outer transactions to finish. Run a direct-writer
   smoke test with the legacy login. Only then use the migrator that knows the installed revision
   to run `uv run --frozen fast-ddd-alembic downgrade <previous-service-revision>`. Check the
   version table, the function's absence and a second direct-writer smoke test. For reinstall,
   repeat steps 1–3. Keep each target at or above the legacy rollback floor.

## Required tests

From the framework's `example/` directory with Docker running:

```sh
uv run --frozen python -m pytest -c pytest.ini -q -s tests/template/write_function_rollout
```

From an isolated generated service with its lockfile and Docker ready:

```sh
make kernel-version
scratch=$(mktemp -d)
cp -R .agents/skills/fast-ddd/references/example/tests/template/write_function_rollout "$scratch/"
uv run --frozen python -m pytest -c pytest.ini -q -s "$scratch/write_function_rollout"
```

- `test_install_downgrade_reinstall` models the drain point by closing the final function
  transaction and running a direct-writer smoke test before downgrade. It checks direct writes
  after removal, reinstalls before calling the function again, and verifies revision ancestry,
  preserved data and OIDs, and rejection below the floor.
  `test_function_acl` checks the real logins, exact routine ACL and both permission failures.
- `test_both_lock_orders` requires PostgreSQL to identify the other backend as the transaction
  blocker before releasing the first writer. Compare the returned revisions against each
  committed row and audit entry. `test_read_committed_snapshot` keeps the writer's update
  blocked while the publisher changes the marker. It commits the change either before the
  blocked update can proceed or after the writer has returned the old marker.
- `test_driver_call` observes the driver's actual parameter order and SQL on both paths.
  `test_scope_and_commit`, `test_check_rollback`, and
  `test_deferred_constraint_rolls_back_entire_transaction` verify the caller's transaction,
  trigger effects, and readback after success and failure.

### Read the diagnostics

One run on an isolated PostgreSQL 18 container with SQLAlchemy 2.1.5 and asyncpg 0.32.0 used
four stock rows, two tenant markers, and one adjustment per path. The legacy path emitted
two client SQL statements and the function path emitted one. This count includes statements sent
by the operation through the observed cursor. It excludes transaction protocol commands, fixture
queries, and statements executed inside the function and trigger.

| Path | Samples | Call (ms) | Call through commit (ms) | Hold interval bounds (ms) |
|---|---:|---:|---:|---:|
| Legacy | 1 | 4.905 | 5.842 | 0.043 to 5.842 |
| Function | 1 | 3.908 | 4.797 | 0.075 to 4.797 |

The call begins on an already checked-out connection and runs until the adapter returns. The
lower bound on row-lock hold time runs from the successful call's return to commit start. The
upper bound runs from call start to commit acknowledgement. Both bounds follow from the lock
being acquired during the write and held to the end of the transaction.

In the same run, PostgreSQL observed a 1.413 ms waiter lower bound for legacy → function and
a 0.334 ms lower bound for function → legacy. The holders were still open when PostgreSQL
confirmed those waits. The holders' post-return hold lower bounds were 7.896 ms and 4.622 ms
respectively. `wait_floor_ms` runs from the server-reported wait start to observation while
blocked. `waiter_call_ms` runs from task scheduling through result observation. Repeat with
representative data, concurrency, and sample sizes when evaluating latency for a rollout.

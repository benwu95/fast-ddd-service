# Verify brownfield PostgreSQL writes

Use this worked example when a repository must write through an existing PostgreSQL schema. Its synthetic legacy migration creates a scoped inventory row, a request ledger with a named unique constraint, and an INSERT trigger. The two writers use SQLAlchemy Core and typed textual SQL through the same asyncpg dialect and transaction contract.

## Reproduce the schema and run the example

In the framework repository, run `cd example && uv run --frozen pytest -qs tests/template/brownfield_write_verification`. In a generated service, copy the complete reference package, including its migrations, into the service's tests and use the service's pytest configuration:

```bash
cp -R .agents/skills/fast-ddd/references/example/tests/template/brownfield_write_verification tests/
uv run --frozen pytest -c pytest.ini -qs tests/brownfield_write_verification
```

The [`references/example/tests/template/brownfield_write_verification/`](example/tests/template/brownfield_write_verification/) starts a disposable `postgres:18` database. Alembic upgrades it to `legacy_write_0001` using the original fixture revision. The test checks the revision from PostgreSQL. When adapting the example, set the image version and migration target to those deployed by the legacy service, with its original version table, `search_path`, and migrations. If the service migrates an existing database into a new migration chain, validate that transition separately using the [brownfield migration recipe](recipes/brownfield-migration.md). Set the transaction isolation explicitly and write down the server and driver versions used to reproduce a failure.

## Verify statement shape and effects

1. Execute the repository's real statement with the same parameter mapping it uses in production. In Core, give WHERE binds distinct names such as `where_item_id` and SET binds names such as `set_quantity`. `test_where_bind_collision` reproduces the actual `CompileError` from `execute()` and verifies no cursor call took place. `test_wrong_legacy_column_rolls_back_outer_write` executes the bad projection through asyncpg against the legacy revision, checks `42703`, and reads back the original row after rollback.
2. Attach a cursor probe only to the connection under test. Record the driver SQL, positional values, Python types, and PostgreSQL bind casts. `test_insert_trigger_and_cold_update` passes the captured SQL and binds to `exec_driver_sql("EXPLAIN " + sql, parameters)`, using plain `EXPLAIN` to plan the write without applying it again. A prepared statement can help check parameter types and schema analysis on the same backend. Execute the actual DML separately to verify effects. `EXPLAIN ANALYZE` executes DML and can fire triggers. Use synthetic values for diagnostics and redact sensitive values when adapting the probe. [SQLAlchemy cursor events](https://docs.sqlalchemy.org/en/21/core/events.html) [PostgreSQL PREPARE](https://www.postgresql.org/docs/18/sql-prepare.html) [PostgreSQL EXPLAIN](https://www.postgresql.org/docs/18/sql-explain.html)
3. Assert `RETURNING`, the affected-row count, and a SELECT from a separate connection before and after COMMIT or ROLLBACK. The example stores an INSERT trigger's normalized quantity, then runs a cold direct UPDATE and verifies the original negative input is stored unchanged. Bound the stored update timestamp using the database's `clock_timestamp()`. Test both `integer` endpoints plus one value on either side. For failure, retain the original asyncpg error text or SQLSTATE and verify which writes survive the SAVEPOINT or outer rollback.
4. Put the authorized tenant, key, owner, and writable predicate in the mutation. For retryable requests, claim the authenticated request key in the ledger with `ON CONFLICT ON CONSTRAINT ledger_tenant_request_key DO NOTHING RETURNING request_id`. Keep a successful claim and its mutation in the same SAVEPOINT and outer transaction. Roll back the claim if the mutation matches zero rows. The example checks the real `23505` and constraint identity with a direct duplicate INSERT, recovers the SAVEPOINT, then checks which writes the outer commit made visible. [PostgreSQL INSERT](https://www.postgresql.org/docs/18/sql-insert.html)

## Verify contention and scope

Run `test_legacy_writer_lock_order` in both directions. At READ COMMITTED, the holder writes and retains the lock. The waiter reads the last committed authorization. The holder revokes authorization on that same row before allowing the waiter to issue its UPDATE. A third connection confirms that the waiter is blocked by the holder. After the holder commits, PostgreSQL rechecks the predicate on the updated row. The waiter must return zero rows and roll back its ledger claim. Read back the holder, denied waiter, and successful independent-key request states separately. Repeat a committed request through the other writer and check that its quantity and timestamp are preserved. [PostgreSQL READ COMMITTED](https://www.postgresql.org/docs/18/transaction-iso.html)

The observer checks `pg_blocking_pids()` and pairs the waiter's ungranted transaction ID lock with the holder's granted lock on that exact ID. The default sampling interval is 10 ms, the minimum logged wait from PostgreSQL's `pg_locks.waitstart` is 25 ms, and the observation deadline is 5 s. Use backend PIDs and transaction IDs to correlate the pair. A savepoint can introduce a subtransaction ID, so keep the matched lock ID separately from each writer's reported top-level transaction ID. Hold the transaction open until the observer finds the pair, then verify that a write to an independent key commits and is visible while the holder still holds its lock. [PostgreSQL lock view](https://www.postgresql.org/docs/18/view-pg-locks.html) [Blocking PIDs](https://www.postgresql.org/docs/18/functions-info.html)

| Interval | Evidence |
|---|---|
| Connection acquisition | Monotonic time from initiating pool checkout to obtaining a connection, including connection setup if needed |
| Cursor | `before_cursor_execute` and `after_cursor_execute` for the actual UPDATE and its positional values |
| Observed lock | Matched PIDs and lock xid, PostgreSQL wait start and sample timestamp, elapsed wait lower bound, threshold and poll count |
| Commit | Separate monotonic interval around each outer commit, plus a fresh read by the observer |

Read coverage as matched waits divided by expected waits. Each same-key orientation reports 1/1 on success, so a complete two-orientation run must observe 2/2. Report missed or timed-out samples as unobserved. For the independent key, successful commit and readback before the holder's release prove that completion did not require that holder to release its transaction. This proof is scoped to the named holder, and the test can neither rule out unrelated short waits nor use polling as a complete timing trace. Keep server timestamps and application monotonic intervals on their respective clocks.

This scope check relies on the mutable authorization predicate living on the row PostgreSQL locks. If authorization comes from another table, define how revocation and writing serialize on that data and add a matching contention test. Reserve separate connections for the holder, waiter, observer, and independent-key control so pool contention cannot stand in for database lock evidence.

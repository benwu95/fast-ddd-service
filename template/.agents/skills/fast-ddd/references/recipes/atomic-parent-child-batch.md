# Recipe: Atomic parent-child batch creation

## When to use

Use this opt-in recipe when a newly created parent represents a bounded set of children with
a shared lifecycle. The command commits the parent, its children and the result rows together.
The caller receives one parent ID for the group.

| Business contract | Limit and response | Failure and acceptance |
|---|---|---|
| One parent owns the group | The sample accepts 1–100 distinct children. Return one parent ID, including on a same-payload replay. | A failed write or commit rolls back all rows for the group. Run the PostgreSQL and Redis cases below. |
| Each request item can complete on its own | Use the existing `MAX_BATCH_ITEMS` limit of 100 and request-ordered item outcomes, with 207 for partial success. | Use `run_batch()` and its per-item fallback on unexpected whole-batch failure. Follow `references/recipes/batch-operations.md` for its cases and exceptions. |

## Files to change

- Put the parent, child, result and durable request-key constraints in the service's Alembic
  migrations and storage layer. The synthetic schema in
  `references/example/tests/template/atomic_parent_child_batch/conftest.py` is disposable test DDL.
- Adapt `references/example/tests/template/atomic_parent_child_batch/command.py` in the service
  command and persistence layers. Preserve the service's domain invariants, events and
  authorization. The sample uses set-based SQL for its own tables.
- Reuse the service's authenticated scope at the entry point and its client lifecycle for
  Redis and notification I/O. For HTTP, use the authenticated organization, a bounded request
  model, a single response such as `{"parentId": ...}`, and the service's existing Problem
  mapping for invalid batches and reuse of a request key with different content.
  Follow `references/rules/security.md` and `references/rules/api.md`.

## Steps

1. **Validate before I/O.** Cap the sample at 100 child IDs and reject an empty group, duplicates
   and out-of-range IDs. The sample uses PostgreSQL positive `int` keys (1–2,147,483,647) for the
   organization, request and child IDs. Sort children by ID because order has no business meaning
   here. Persist and compare all business-significant fields when adapting the request payload.
2. **Own the commit boundary.** Use `current_session_provider()` from `fast_ddd_adapter.session`
   to reject an already active provider at this entry, then call `execute(operation)` from
   `fast_ddd_adapter.controller` once. This entry returns the parent's ID after its own commit.
   If an outer command owns the transaction, let it stage the writes and own the response.
3. **Get the lock before the replay lookup.** Acquire `pg_advisory_xact_lock(organization_id,
   request_key)` before taking row locks and run the scoped parent lookup as a separate statement
   under READ COMMITTED. The next statement can see a prior holder's commit. Reserve this
   advisory key space for the use case and have every writer follow the same order. Back the key
   with `UNIQUE (organization_id, request_key)`. Return the stored ID for the same canonical
   payload, and raise a conflict for a different payload. Set a bounded PostgreSQL lock timeout
   and retry transient failures at the command boundary with the original key. This fixture
   assumes READ COMMITTED. Validate the replay strategy independently if changing isolation.
   [PostgreSQL transaction isolation](https://www.postgresql.org/docs/18/transaction-iso.html)
4. **Give the pre-write Redis marker a finite lifetime.** On the new-write path, issue
   `SET key attempted NX EX 60` with the organization and request key in the Redis key before
   the first DML. Give the client connect and command timeouts. An existing key leaves its value
   and expiry intact and the transaction can proceed. A Redis exception aborts the attempt. A
   failed database operation or a lost Redis acknowledgment can leave the marker until expiry.
   Treat it as a short-lived attempt signal and use the committed PostgreSQL row to decide replay.
   [Redis SET](https://redis.io/docs/latest/commands/set/)
5. **Write parent, children, then results.** Use the explicit parent `RETURNING id` for the response
   and foreign keys. Bulk insert children in ascending `item_id` order, then insert their result
   rows in that order. Correlate by keys if an adapted query returns multiple rows. Keep each
   statement on the active session. Let DML and commit errors reach the transaction owner.
6. **Schedule one notification after success.** Use `after_commit(hook)` on
   `fast_ddd_adapter.session.SessionProvider` and capture the parent ID. The hook runs after
   commit and session cleanup on the creating request. Use a bounded transport timeout.
   Transaction rollback leaves the hook uncalled. A replay can return the committed ID while the
   creator's hook is still running or after the original response was lost. Other requests can
   interleave and ordinary hook failures are logged. A process failure can
   lose a notification, and replay returns the original ID without rescheduling it. Use
   transactionally enqueued work or a durable outbox if the service requires delivery retry.
   See `references/recipes/brownfield-transaction-side-effects.md` for delivery policies.

## Required tests

Run the sample from the framework's `example/` directory using the locked environment and Docker.

~~~sh
uv run --frozen python -m pytest -q tests/template/atomic_parent_child_batch
~~~

In a generated service, run the reference package with that service's kernel and pytest
configuration. The Redis client here is a temporary dependency of the acceptance command.

~~~sh
make kernel-version && (
  scratch=$(mktemp -d) || exit
  trap 'rm -rf "$scratch"' EXIT
  cp -R .agents/skills/fast-ddd/references/example/tests/template/atomic_parent_child_batch "$scratch/"
  uv run --frozen --with redis==7.4.0 python -m pytest -c pytest.ini -q "$scratch/atomic_parent_child_batch"
)
~~~

| Case | PostgreSQL, Redis and caller checks |
|---|---|
| Successful create | An independent PostgreSQL connection reads empty sets before commit and the complete group when the hook starts. The caller receives the same parent ID the hook observes. |
| Last DML or commit fails | Force an immediate result constraint or a deferred foreign-key violation. The observer reads empty sets, the notification count stays zero, and the Redis marker remains subject to its TTL. Repair the data or constraint and retry with the original key while the marker exists. |
| Two writers compete | Observe the second writer blocked on the first transaction's advisory lock. Check same-payload replay, a conflicting payload, and a waiting writer proceeding after rollback. Check the row set, Redis marker and one notification. |
| Replay after commit | Allow a replay to complete while the creating request's hook is waiting. Compare parent IDs and count notification attempts. |
| Input, scope and cost | Reject invalid input before SQL or Redis I/O, keep organization keys independent, and use the same SQL statement count for 1 and 50 children. |

For the independent-item contract, run the HTTP 207 and rejection cases in
`references/example/tests/port/test_invoice_api.py`. In the framework kernel suite,
`tests/adapter/test_controller.py::test_batch_falls_back_per_item_on_integrity_error` forces a
duplicate and checks that the other items and their notifications still succeed. Apply
`references/rules/testing.md` and use the service's own `make check` when adopting either recipe.

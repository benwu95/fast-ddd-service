# Recipe: Resume ordered dispatch after a committed command

## When to use

Use this recipe when a command commits business data and a worker must deliver several
ordered effects. Retrying the command must return the first committed result even when its
inputs were consumed. Choose a stable command key before the first attempt, scope it to the
authenticated organization and operation, and reuse it when the commit result is uncertain.
Use `references/workflows/background-task-and-cron.md` for a single retryable effect, or
`references/recipes/brownfield-transaction-side-effects.md` when callers need the existing
timing and failure propagation of direct calls.

## Files to change

- Add a service-owned Alembic migration and repository for the result and dispatch state.
  Use `references/example/tests/template/durable_multi_step_dispatch/conftest.py` for the
  schema shape, and follow `references/rules/layering.md` and `references/rules/security.md`.
  The sample balance and its write-count trigger serve the acceptance tests.
- Adapt the command, worker orchestration, and recovery operation in
  `references/example/tests/template/durable_multi_step_dispatch/dispatch.py`.
  Register the payload and handler in your worker wiring as in the background task workflow.
- Adapt the PostgreSQL cases in
  `references/example/tests/template/durable_multi_step_dispatch/test_durable_dispatch.py`
  to exercise the service's real command inputs, deployment versions, and transport outcomes.

## Steps

1. **Commit the result and intent together.** In `execute(operation)` from
   `fast_ddd_adapter.controller`, serialize admission by the service's business row or
   unique receipt key. Once admitted, look up the receipt by organization, command type, and
   key before reading consumable inputs or applying writes. In the worked example, all
   writers for an organization lock the same balance row and the receipt lookup is a
   subsequent statement at READ COMMITTED. Keep that lock row available for the replay
   window, or claim the unique receipt key first when the business row can disappear.
   Identical retries read the saved ID and result.
   Reject a reused key with a different request. Store the original work inputs, stable
   result, and the first pending step in the same transaction as the business update; call
   `enqueue(task_name, data, organization_id=organization_id)` on
   `fast_ddd_adapter.task_queue.TaskQueue` in that transaction. The queue payload carries
   the dispatch ID and organization. A nested command's result becomes visible when the
   outer transaction commits. Retain receipts for the full caller replay window.
2. **Claim one step and close the business connection.** Register the typed payload with
   `task(name, payload, handler)` with a `fast_ddd_port.models.MessageModel` payload on `fast_ddd_port.tasks.TaskRegistry`, and use
   `build_worker(connection, registry, session_factory)` from `fast_ddd_port.tasks`.
   The kernel enters a lazy `fast_ddd_adapter.session.SessionProvider` for the handler.
   Keep that session unused and inject the existing session factory into the dispatch
   service. Use a separate `async_sessionmaker.begin()` for each claim and confirmation
   so each commits and closes independently. A nested `execute()` inside the wrapper
   creates a SAVEPOINT. The claim locks the organization's dispatch row, checks readiness
   against the current PostgreSQL clock, and stores a fresh lease token and expiry. Call
   the transport after the claim commits and its connection returns to the pool.
   [PostgreSQL clock functions](https://www.postgresql.org/docs/18/functions-datetime.html#FUNCTIONS-DATETIME-CURRENT)
3. **Send with the original key and payload.** Use a stable dispatch ID and step name as
   the idempotency key. Configure transport timeouts shorter than the lease and check
   downstream key scope and retention against the longest recovery window. A timeout or
   cancellation can occur after the receiver accepted the operation. Repeating an accepted
   request gives one remote effect while the receiver honors the key. A receiver offering
   only at-least-once delivery may apply the same request twice, including a late request
   for an earlier step. If downstream order must hold for external effects, enforce
   deduplication or sequencing at that boundary.
4. **Confirm one step in another short transaction.** After a receipt, lock the same row
   and advance only when the organization, step, lease token, and unexpired database time
   match. Confirm any receipt data needed by later steps in that same transaction. Clear
   the lease as part of confirmation and then claim the next step. A stale confirmation
   updates zero rows; stop that worker. The lease protects local progress, while the
   receiver's contract controls remote acceptance.
5. **Recover using the checkpoint.** An interrupted worker leaves the current step
   unconfirmed. A retry during a valid lease can exit without sending. Monitor incomplete
   dispatches and schedule bounded recovery for rows with no lease or an expired lease,
   including jobs that exhausted their retries or disappeared. Call `requeue` from a
   maintenance task or management entry point authorized to requeue work for the target
   organization. The helper checks the organization and checkpoint before enqueuing a new
   job. In a scheduled scan use explicit cross-organization access only to identify candidates and
   dispatch each job with its own organization. Duplicate queue wakeups can race for a
   lease. Use queue job status for diagnosis and the service row to decide what remains.
6. **Keep a receipt for consumable external input.** For a Redis-backed recipient batch,
   persist a sealed, stable batch identifier with the PostgreSQL dispatch intent. If a
   step consumes that batch, own a Redis operation that reads an existing receipt by
   step key, or stores the recipient snapshot and consumes the batch atomically. Store
   the snapshot before deleting the source and validate the keys and arguments up front.
   Pass keys explicitly to a Redis script and keep them in one hash slot in Redis Cluster.
   Keep the receipt readable after a lost reply and until the snapshot is committed to the
   PostgreSQL checkpoint. Test expiry, eviction, and failover with the deployed Redis
   settings before relying on it. The worked example consumes input in PostgreSQL.
   [Redis Lua scripting](https://redis.io/docs/latest/develop/programmability/eval-intro/)
   [Redis Cluster specification](https://redis.io/docs/latest/operate/oss_and_stack/reference/cluster-spec/)
7. **Cut over at a recorded boundary.** Deploy the schema and new worker registration
   before routing new command keys to the durable path. Keep retries of old commands and
   queued jobs on their original path while draining them. To transfer an unfinished job,
   stop its old dispatch path and reconcile the first result, original inputs, stable
   per-step keys and last confirmed prefix from authoritative records. Initialize the
   new checkpoint with those values and enqueue under the same organization. Send items
   with missing or ambiguous records to manual reconciliation. Keep the original
   step names and payload interpretation available for in-flight durable jobs during
   later deploys, or drain them before retiring that version.

## Required tests

Run from the framework's `example/` directory in a locked environment with Docker.

~~~sh
uv run --frozen python -m pytest -c pytest.ini -q tests/template/durable_multi_step_dispatch
~~~

From a generated service, run the reference package with the service's own lock and pytest config.

~~~sh
make kernel-version && (
  scratch=$(mktemp -d) || exit
  trap 'rm -rf "$scratch"' EXIT
  cp -R .agents/skills/fast-ddd/references/example/tests/template/durable_multi_step_dispatch "$scratch/"
  uv run --frozen python -m pytest -c pytest.ini -q "$scratch/durable_multi_step_dispatch"
)
~~~

| Case | Evidence |
|---|---|
| Commit and rollback | An independent PostgreSQL connection sees the saved result, dispatch and real job after commit. It sees no dispatch or job and no business update after rollback. The worker's first send sees the committed lease and zero checked-out business connections. |
| Same-key retry | The first result is returned after its source inputs are consumed. Two concurrent writers compete on the PostgreSQL row and a trigger counts one update. Reusing the key with a different amount is rejected. |
| Failure between steps | The receiver sees one reserve and one notify in order. The confirmed reserve is skipped on recovery. |
| Accepted request with lost reply | The receiver sees two identical notify requests, using the original key and payload. The test receiver applies the notify effect once with deduplication and twice in the at-least-once case. |
| Cancellation, expiry and takeover | Cancel after claim, renew processing from the saved step, and verify that expired or replaced tokens fail to confirm. Concurrent wakeups and cross-organization attempts leave progress consistent. |

When adapting this recipe, replay these cases against the deployed receiver or SDK and verify
its actual key scope, retention, and delivery effects. Run the service's normal `make check`.

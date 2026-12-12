# Take over a Redis Stream consumer group

## When to use

Use this recipe on request for an existing Redis Stream worker. Keep the deployed stream
key, group, routing, history cutoff, pending entries list (PEL) and failure policy. Use
`references/workflows/mq-consumer.md` for RabbitMQ. Its subscriber wrapper owns a different
delivery protocol.

Before cutover, capture the live group cursor, pending IDs by consumer, delivery counts,
claim threshold, heartbeat cadence, retry budget and terminal action. Check the actual
worker's group creation site and payload decoder. Compare traces for the same cases on
isolated copies before allowing mixed workers. If an old worker can ACK unconditionally,
drain it before enabling claims by the new version. Apply the same rule on rollback.
Keep entries until acknowledged. A trimmed pending ID cannot reconstruct the payload.

## Files to change

- Put Redis calls, decoding, liveness and shutdown under the service's `app/port/`.
  Register a separate worker entry point with the existing Redis URL, group and timeouts.
  Give each live process a unique consumer name. Keep the client open through cleanup.
- Reuse the controller under `app/adapter/controller/`, the service use case and its
  repository. Confirm the deployed idempotency key and transaction boundary first.
- Start with `references/example/tests/template/redis_stream_consumer/`. The sample
  uses synthetic flat UTF-8 fields on `orders` / `billing`, a single in-flight entry
  per worker and a short drain on a finite backlog. Pin the service's own Redis client
  when adopting it. The reference package alone adds no runtime dependency.

## Steps

1. Leave creation with the existing provisioner. Only there, use `Stream.ensure_group()`
   for the sample's `XGROUP CREATE orders billing $ MKSTREAM`. BUSYGROUP preserves both
   unread history and pending deliveries. A fresh group starts **after** the current tail.
   On NOGROUP, stop readers and claimers, check the key and deployment, and reconcile
   against durable results before approving recreation. A new group loses its old cursor,
   consumers, PEL and delivery counts. Starting at $ skips even entries written during
   the outage. Replay missing work from the retained stream or upstream log with the
   original business keys. If the old policy requires a saved ID or 0-0, provision that
   cutoff instead. Never reset a healthy group during deployment.
2. Read new work with XREADGROUP and `>`. In `stream.py`, XAUTOCLAIM starts at 0-0 and
   follows every returned cursor until 0-0, including empty pages. Stop and reconcile
   deleted IDs. Use the existing minimum idle time. Zero is a forced handoff in tests.
   In a continuous worker interleave bounded claim pages with new reads. Run a heartbeat
   below the idle threshold while processing long jobs and stop it before cleanup.
   The sample exposes the tick directly so tests can place it on either side of a claim.
3. Use the same Lua guard for heartbeat and ACK. Inspect XPENDING for the exact entry ID
   and compare both consumer and delivery count before XCLAIM JUSTID or XACK within
   that script. A heartbeat resets idle without spending a delivery. A later claim can
   return to the same name, so checking only the name admits an obsolete attempt.
   Stop starting work on lease loss. In-flight SQL may still commit.
4. Route both Credited and Debited through the same group. In `worker.py`,
   `fast_ddd_port.models.MessageModel` maps eventId, organizationId, eventName and
   amount. Validate the trusted producer and tenant before opening
   `unit_of_work_context(user=user, organization_id=tenant, parent_event_id=event_id)`
   from `fast_ddd.context`. Give each delivery its own
   `session_provider_scope(SessionProvider(factory))` from `fast_ddd_adapter.session`.
5. In `controller.py`, the controller owns the outermost `execute(operation)` from
   `fast_ddd_adapter.controller`. A nested SAVEPOINT cannot authorize an ACK.
   The immutable ledger row doubles as the deduplication record. A given tenant and
   event ID must always identify the same input. Independent tenants can reuse IDs.
   For globally unique IDs the kernel's `fast_ddd_adapter.messaging.claim_message`
   instead keys its inbox by subscriber and event ID. Keep that claim and the business
   change in one transaction if that is the existing contract.
6. Register `provider.after_commit(hook)` on `fast_ddd_adapter.session.SessionProvider`
   only for a new row. The sample publisher is best effort. The hook can fail or the
   worker can stop before sending. A replay skips the hook for a duplicate. For durable
   delivery see `references/recipes/durable-multi-step-dispatch.md`.
7. Keep retry policy explicit. Here the first read and one claim consume the two
   deliveries, including claims followed by cancellation. Validation and ledger
   constraint failures retry while budget remains. A delivery beyond the limit skips
   the controller. The example logs exhaustion and attempts conditional ACK. If the
   deployed policy requires quarantine, persist it idempotently before ACK. On an
   unexpected error propagate and inspect the PEL and ledger before retrying.
8. On shutdown stop polling, cancel or finish the active handler, await it and stop
   heartbeat tasks. In `drain()` the finally block atomically removes an empty consumer.
   XGROUP DELCONSUMER with pending work would make it unclaimable. Leave that owner
   registered until a successor claims its entries, then repeat the empty check for
   the retired name. Close clients and dispose the engine last.

## Required tests

Use Docker. In the framework's `example/` run
`uv run --frozen python -m pytest -q tests/template/redis_stream_consumer`.
From a generated service root run the shipped copy outside its normal test tree.

~~~sh
make kernel-version && (
  scratch=$(mktemp -d) || exit
  trap 'rm -rf "$scratch"' EXIT
  cp -R .agents/skills/fast-ddd/references/example/tests/template/redis_stream_consumer "$scratch/"
  uv run --frozen --with redis==7.4.0 python -m pytest -c pytest.ini -q "$scratch/redis_stream_consumer"
)
~~~

`test_stream.py` uses real Redis 7.2 for history, recreation, pagination, heartbeat
and A → B → A fencing. `test_worker.py` adds PostgreSQL 18, kernel transactions and a
separate SQL observer. The publisher is an async test double. These tests do not run
a downstream SDK, an external receiver or a production polling scheduler.

Correlate stream, group, entry ID, owner, attempt and tenant/event ID with the committed
ledger delta, publish attempts and completions, receipt outcome, acked flag and current
PEL owner. Keep sensitive payloads out of logs.

| Observation | Business and publisher | Transport |
|---|---|---|
| applied | One committed signed delta, one publish attempt. A normal hook exception is logged. | ACK only while current. |
| duplicate | Existing row, no second publish. | Current delivery can ACK. |
| stale at entry | No controller call. | No ACK or renewal. |
| Transfer during publish | Observer sees the row while the hook waits. | Old receipt is applied with acked false. Successor sees duplicate, ACKs and empties the PEL. |
| retry | Invalid input or rolled-back write, no publish. | No ACK. Keep pending. |
| exhausted | No successful write on this attempt. Record the terminal decision. | Guarded ACK, then process later entries. |
| Cancellation during publish | Committed row survives, completion unknown. | Cancellation propagates without a receipt. Pending survives shutdown for takeover. |
| Lost ACK reply | Check durable state separately. | Unknown outcome. Recheck PEL before any recovery. |

Run `make check` after adapting the recipe to the service.

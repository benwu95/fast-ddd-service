# Recipe: Keep an existing SQS worker through a service migration

## When to use

Use this for a service that already owns SQS queues, an async SDK client and separate
primary and dead-letter queue (DLQ) deployments. Keep its queue identities, payload,
redrive policy, retry budget and job outcomes. For RabbitMQ, keep
`references/workflows/mq-consumer.md` and its subscriber wrapper. For an independent API,
see `references/recipes/http-sql.md`. The API never starts these pollers.

## Files to change

- Adapt `references/example/tests/template/brownfield_sqs_worker/worker.py` into the
  service's worker entry point and SQS port. Supply the service's existing async client
  through the `connect` context manager. Keep SDK types out of the command.
- Split `references/example/tests/template/brownfield_sqs_worker/command.py` into the
  service's controller, use case and repository per `references/rules/layering.md`.
  Map the state transition to existing tables and locks.
- Adapt `references/example/tests/template/brownfield_sqs_worker/conftest.py` and
  `references/example/tests/template/brownfield_sqs_worker/test_worker.py` to the service.
  Use a disposable PostgreSQL database. The fixture creates and drops its own tables.
  The deferred constraint, part numbers and write counter are test instruments.

## Steps

1. **Capture the deployment contract.** Record the two URLs and ARNs, source queue's
   target ARN and receive limit, trusted publishers, visibility and shutdown budgets.
   Preserve the service's flag names and defaults. In the example, the first supplied
   value wins, CLI before environment before default. An explicit empty value is an
   error even if the next source has a valid value.

   | CLI | Environment | When absent from both |
   |---|---|---|
   | `--role` | `SQS_ROLE` | `primary` (or select `dlq` explicitly) |
   | `--primary-url` | `SQS_PRIMARY_URL` | reject |
   | `--dlq-url` | `SQS_DLQ_URL` | reject |
   | `--primary-arn` | `SQS_PRIMARY_ARN` | reject |
   | `--dlq-arn` | `SQS_DLQ_ARN` | reject |
   | `--max-receive-count` | `SQS_MAX_RECEIVE_COUNT` | reject |

   Run one process per role. The process passes `sys.argv[1:]`, `os.environ`, its validated
   async PostgreSQL DSN and client factory to the same `main` exercised in the tests.
   Install handlers once in the owning process. For example, on Unix, with the service's
   `dsn` and `connect` already provided:

   ```python
   import asyncio
   import os
   import signal
   import sys

   async def run():
       stop = asyncio.Event()
       loop = asyncio.get_running_loop()
       for sig in (signal.SIGTERM, signal.SIGINT):
           loop.add_signal_handler(sig, stop.set)
       await main(sys.argv[1:], environ=os.environ, dsn=dsn, connect=connect, stop=stop)

   asyncio.run(run())
   ```

2. **Check before polling.** Map `attributes(url)` to
   [GetQueueAttributes](https://docs.aws.amazon.com/AWSSimpleQueueService/latest/APIReference/API_GetQueueAttributes.html).
   Request `QueueArn` on both queues and `RedrivePolicy` on the source. Return the
   response's `Attributes` map. Both roles verify both distinct ARNs, the DLQ target and
   `maxReceiveCount` and fail startup on mismatch. Grant these reads or move them to an
   equivalent deployment gate when the roles cannot read both queues. Never repair a
   policy from the poller. Keep redrive with SQS.
3. **Own one delivery at a time.** Map `receive` to
   [ReceiveMessage](https://docs.aws.amazon.com/AWSSimpleQueueService/latest/APIReference/API_ReceiveMessage.html)
   with the selected `QueueUrl`, `MaxNumberOfMessages=1`, `WaitTimeSeconds=10` and
   `VisibilityTimeout=30`. Return `None` for an empty poll or a fresh `Delivery` with
   that response's `ReceiptHandle` and `Body`. Set the SDK read timeout above the long
   poll and fit its retries inside the outer 15-second deadline. Poll errors exit for
   supervised restart. Configure bounded client acquisition, cancellation and close.
   The per-delivery task group waits 10 seconds before the first renewal and again
   after each completed renewal. Map `extend` to
   [ChangeMessageVisibility](https://docs.aws.amazon.com/AWSSimpleQueueService/latest/APIReference/API_ChangeMessageVisibility.html)
   with the same URL and receipt and a fresh 30 seconds. Bound each renewal to 5 seconds.
   Allow slack for latency and scheduling. A receipt does not grant exclusive execution.
4. **Commit one business decision.** Accept the organization only from an authorized
   producer and validate it against the service's tenant rules before binding it.
   The fixture assumes a trusted queue. Parse the camelCase payload with
   `fast_ddd_port.models.MessageModel`. For each delivery enter
   `unit_of_work_context(user=user, organization_id=job.organization_id)` from
   `fast_ddd.context` and `session_provider_scope(provider)` from `fast_ddd_adapter.session` with a fresh
   `fast_ddd_adapter.session.SessionProvider`. The controller calls `execute(operation)`
   from `fast_ddd_adapter.controller` as the outer transaction. Keep SQL in the repository.

   The example treats one resource per organization as one irreversible decision.
   Every writer locks the same parent (`part = 0`) at READ COMMITTED. While pending,
   the primary marks the parent and all children done, or the DLQ marks them failed.
   The first commit wins. The same job and competing jobs then commit a no-op. Use
   this only if losing jobs are safe to acknowledge. For reusable resources include
   a generation in the lock and update predicate. Keep the service's own DLQ action
   and deduplication key if its business rule differs.
5. **Acknowledge after commit.** Signal the heartbeat to finish and await its group,
   including any outstanding renewal. Only then call
   [DeleteMessage](https://docs.aws.amazon.com/AWSSimpleQueueService/latest/APIReference/API_DeleteMessage.html)
   with this delivery's URL and receipt. A validation or transaction failure skips
   deletion. A failed renewal interrupts unfinished work and prevents deletion even
   if commit won the race. Treat an SDK wait that raises `CancelledError` without
   task cancellation as a failed renewal. Propagate worker cancellation and check
   the heartbeat result before deleting. A failed delete can leave committed work visible again.
   Let SQS redeliver and use the new receipt. Never undo a commit on transport failure.
   Monitor unconfirmed deliveries and DLQ age without logging bodies or receipts.
6. **Drain before releasing resources.** Repeated signals set the same event. Finish
   the bounded poll, leave any late delivery unprocessed and stop polling. During an
   active command keep renewing while waiting for PostgreSQL. Allow the transaction,
   heartbeat and confirmation attempt to finish, then exit the SDK context and dispose
   the engine. Only the task group cancels its children on failure. Do not separately
   cancel the heartbeat from a signal handler. Set the deployment grace period above
   the worst-case poll or work path including SDK and DB timeouts and cleanup. Treat
   forced termination as an uncertain outcome and reconcile on replay.

## Required tests

From a generated service root with Docker, copy the executable package outside the
service and run it with the service's locked environment:

```sh
make kernel-version
probe=$(mktemp -d)
cp -R .agents/skills/fast-ddd/references/example/tests/template/brownfield_sqs_worker "$probe/"
uv run --frozen python -m pytest -c pytest.ini "$probe/brownfield_sqs_worker"
uv run --frozen pyright --project pyrightconfig.json "$probe/brownfield_sqs_worker"
```

- Run both roles concurrently through the entry point. Check CLI precedence and
  explicit blanks, wrong identities and redrive mismatches before the first poll.
- Observe committed parent and child rows from a second connection at delete time.
  Force commit and delete failures in both roles, replay with new receipts, and race
  matching and competing jobs. Verify one write per row and untouched neighbors.
- Stop during a poll and a confirmed database lock wait. Hold a renewal open, repeat
  stop and check task completion, client close order and remaining DB connections.
  Exercise renewal failure both before and after commit.
- The local transport scripts deliveries, faults and retries. It exercises the worker
  with real PostgreSQL, without testing SDK serialization, IAM, network timeouts,
  actual visibility expiry or automatic redrive. Before rollout, repeat with the
  pinned SDK and disposable AWS queues under the deployment roles. Verify the real
  CLI and signals, observe redelivery after expiry and movement to the configured
  DLQ, and confirm the existing RabbitMQ tests still pass. Run `make check`.

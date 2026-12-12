# Recipe: Preserve transaction side effects in an existing service

## When to use

Use this recipe when adopting kernel transactions for an existing command whose callers and
external systems already depend on when each side effect runs and how failures stop or continue
the command. Take a baseline against the deployed command and SDK versions before moving each
call. Use the standard hook directly for independent after-commit work whose ordinary failures
are logged and whose later hooks continue. Establish the legacy behavior first if delivery or
caller-visible outcomes are unknown. When a worker must resume ordered delivery after a
process interruption, use `references/recipes/durable-multi-step-dispatch.md`.

## Files to change

- Keep transactional writes and pre-commit effects in the service's command operation. Keep
  post-commit orchestration in the service entry path that owns the outer transaction. Follow
  `references/rules/layering.md` and reuse the service's existing authorization and tenant scope.
- Start with `references/example/tests/template/brownfield_transaction_side_effects/command.py`.
  The example uses a synthetic write table and injected async notification callbacks. Adapt
  the operation and callback arguments to the existing service. Pass stable values across the
  transaction boundary, such as the tuple of written IDs the sample returns.
- Adapt the cases in
  `references/example/tests/template/brownfield_transaction_side_effects/test_transaction_side_effects.py`
  to verify the service's actual call order, transport outcomes, caller exceptions and persisted
  rows.

## Steps

1. **Record the policy for each call.** Capture the execution phase, order, inputs, returned
   result or exception, log behavior, what happens on task cancellation and which later calls
   run. Record the calls attempted and the effects observed remotely. Include rollback and
   partial delivery in the baseline. A timeout or cancellation at the caller can also occur
   after the remote system accepted the request.
2. **Keep existing pre-commit effects at their original position.** The sample awaits one
   pre-commit notification after each INSERT. A failure escapes the operation and rolls back
   the database writes. Earlier notifications delivered to an external system remain observable
   after either transaction or SAVEPOINT rollback. Preserve any existing compensation policy
   and verify what is actually delivered.
3. **Wait at the outer boundary for effects whose failure must reach the caller.** At the
   service-owned entry, use `current_session_provider()` from `fast_ddd_adapter.session`.
   The entry must use the provider for this unit of work and reject an already active provider
   before writing or notifying. It then awaits `execute(operation)` from
   `fast_ddd_adapter.controller`. A nested `execute()` only releases a SAVEPOINT on success
   and leaves the enclosing transaction active. When the service composes commands, the outer
   owner calls the composable write operation, gathers results only from successful
   SAVEPOINTs, and runs the required notifications after its outer `execute()` succeeds.
   [SQLAlchemy SAVEPOINT behavior](https://docs.sqlalchemy.org/en/21/orm/session_transaction.html#using-savepoint)
4. **Keep kernel hook semantics where they fit.** Register one independent call per
   `after_commit(hook)` on `fast_ddd_adapter.session.SessionProvider`. A rolled-back
   SAVEPOINT discards its hook registrations. After outer commit, the provider attempts
   session close, clears provider state and runs the selected hooks. Each ordinary exception is
   logged and the next hook runs. Task cancellation interrupts the sequence. In the worked
   example the hooks run before the required post-commit notifications. If the legacy contract
   interleaves those policies or needs required calls first, orchestrate the affected calls in
   the service's ordered post-commit sequence. Catch and log `Exception` around each individual
   call whose ordinary failure must allow continuation. Let cancellation propagate.
5. **Separate committed state from the caller's result.** After a successful return from outer
   `execute()`, sequentially await the required calls and allow their exceptions and task
   cancellation to propagate. If session close raises after commit, the existing provider still
   attempts selected hooks, and the service's sequential required phase does not begin. A
   post-commit failure can leave committed rows and a delivered prefix. Keep the original
   caller error handling, timeouts and idempotency rules. Before retrying the whole command,
   reconcile its write and delivery outcomes with the service's existing keys or audit records.
   [Python task cancellation](https://docs.python.org/3.13/library/asyncio-task.html#task-cancellation)

## Required tests

Use a Docker daemon and a locked environment. Run the worked example from the framework's
`example/` directory.

~~~sh
uv run --frozen python -m pytest -c pytest.ini -q tests/template/brownfield_transaction_side_effects
~~~

From a generated service, run the copied reference package with that service's lock and pytest
configuration.

~~~sh
make kernel-version && (
  scratch=$(mktemp -d) || exit
  trap 'rm -rf "$scratch"' EXIT
  cp -R .agents/skills/fast-ddd/references/example/tests/template/brownfield_transaction_side_effects "$scratch/"
  uv run --frozen python -m pytest -c pytest.ini -q "$scratch/brownfield_transaction_side_effects"
)
~~~

The fixture uses PostgreSQL 18, an independent READ COMMITTED connection through a separate
engine, and a pool with one writer connection. At the start of each notification it records
whether the writer is still checked out, whether the provider is active and what the independent
connection can see. Its synthetic notifier records both attempts and successful deliveries. Each
cancellation test waits for the specified call to start, then uses `task.cancel()` before the
synthetic delivery is recorded.

| Case | Expected caller, database and side effects |
|---|---|
| Success | Return all IDs. The observer sees rows only after commit and the writer connection has already returned to the pool when the first hook starts. All calls run in order. |
| SAVEPOINT rollback | Keep or roll back the successful nested write according to the outer transaction. Run its hook only after outer commit. Never run the rolled-back SAVEPOINT's hook. Both delivered pre-commit effects remain visible. |
| Operation rollback | Return the original exception. With an error at the first or second pre-commit call, the observer sees no rows and only the previously delivered prefix survives. No post-commit calls run. |
| Deferred PostgreSQL constraint | Return the commit-time foreign key error (SQLSTATE 23503). All pre-commit deliveries survive, no rows persist and no post-commit calls run. |
| Required call 1 or 2 raises or is cancelled | The caller receives the original exception or cancellation. The earlier required deliveries and committed rows survive. Later required calls are skipped. |
| Default hook 1 or 2 raises an ordinary exception | The exception is logged. Later hooks and required calls run, and the caller receives the successful result. |
| Default hook 1 or 2 is cancelled | Cancellation reaches the caller. Later hooks and required calls are skipped, and committed rows remain visible. |
| Entry called inside an active transaction | Reject before any write or notification. |

Repeat these cases against the service's real integration boundaries and compare results to the
deployed baseline. Include any existing transport retry and remote acceptance behavior. Run the
service's usual checks after applying the recipe.

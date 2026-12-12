---
name: fast-ddd
description: Build and change this fast-ddd service, including bounded contexts, aggregates, domain commands, batch operations, event handlers, MQ consumers, background tasks and cron schedules, following the fast-ddd kernel's layering and conventions; on request also adds exports, batch-create/update/delete, archive snapshots, operation history, batch event handlers, realtime push, shared app/lib code or the takeover of an existing PostgreSQL database and its Alembic history, or tables that keep a legacy identity (string ids, composite keys, a string tenant claim, epoch-second times), or preserves an existing FastAPI service's HTTP policy during takeover, or reads tailored service-owned projections from a brownfield PostgreSQL schema, or takes over an existing Redis cache during a mixed-version deployment; also sets up secret protection for the agent host.
---

# fast-ddd

This skill is written for fast-ddd-kernel `0.1.0`.

- Kernel version: `0.1.0`
- Kernel lock: `../uv.lock`

## Step 1: Check the kernel version

Before reading or changing anything else, run `make kernel-version` from the service root, the directory that contains `.copier-answers.yml`.

- The command succeeds: continue.
- The output contains `fast-ddd kernel version check failed`: stop without modifying any file. The check reports version or pinned commit differences and inputs it could not read. Show the output to the user and point them to the section "可選的骨架更新" in `docs/template-operations.md` for the upgrade and re-lock procedure.
- It fails without that message: stop, show the output and say that the check could not run, for example because `uv` could not start. Use the message to distinguish the failure because `make` exits with 2 whenever its recipe fails.

## How to use this skill

- Paths that start with `references/` are relative to the directory that contains this SKILL.md. Every other path, such as `app/...`, `tests/...` or `docs/template-operations.md`, is relative to the service root.
- Pick the workflow that matches the request, read its file, and load only the rules and reference code it lists.
- Before changing an existing HTTP service, use `references/recipes/brownfield-http-policy.md` to confirm its error contract or apply the service owner's recorded decision. Keep the approved scope in force on subsequent changes.
- `references/example/` is a read-only copy of the framework's billing reference service. Copy its patterns into this service's own files; never import from it or edit it.
- Generate only what the user asked for. A new aggregate gets list, get, create, PATCH and delete; anything else needs an explicit request.
- A table that must keep its legacy identity (string ids or a composite key, a string tenant claim, integer epoch times) and meets the three premises in the "When to use" section of `references/recipes/legacy-identity.md` follows that recipe instead of `references/workflows/aggregate.md`; the unit is the table, not the whole context. The domain-command, batch-operation and event-handler workflows, the batch-operations, archive-snapshot and operation-history recipes and `references/decisions.md` do not apply to that table, and the recipe covers CRUD only.
- A code workflow is done when `make check` passes from the service root, including the tests the workflow requires.

## Workflows

| Request | Workflow |
|---|---|
| Add a bounded context | `references/workflows/bounded-context.md` |
| Add an aggregate with default CRUD | `references/workflows/aggregate.md` |
| Add a domain command such as void | `references/workflows/domain-command.md` |
| Add a batch operation such as batch-void | `references/workflows/batch-operation.md` |
| React to a domain event | `references/workflows/event-handler.md` |
| Consume messages from another service | `references/workflows/mq-consumer.md` |
| Add a background task or a cron schedule | `references/workflows/background-task-and-cron.md` |
| Set up secret protection for this agent host | `references/workflows/secret-protection.md` |

## Recipes

Recipes add features that no workflow generates by default. Use one only when the user explicitly asks for that feature, or when a workflow points to it; never add it on your own initiative.

| Request | Recipe |
|---|---|
| Export a filtered list as a spreadsheet | `references/recipes/export.md` |
| Batch-create, batch-update, batch-delete or another batch command | `references/recipes/batch-operations.md` |
| Create a parent, its children and their result rows in one transaction | `references/recipes/atomic-parent-child-batch.md` |
| Keep a snapshot of an aggregate at every change (archive) | `references/recipes/archive-snapshot.md` |
| Show who changed a resource and when (operation history) | `references/recipes/operation-history.md` |
| Handle an event's whole batch at once in an event handler | `references/recipes/batch-event-handler.md` |
| Push changes to frontends in real time | `references/recipes/realtime-push.md` |
| Preserve an existing Socket.IO namespace, room, payload and transport | `references/recipes/legacy-socketio.md` |
| Share core code between bounded contexts (`app/lib`) | `references/recipes/app-lib.md` |
| Take over an existing PostgreSQL database and its Alembic history | `references/recipes/brownfield-migration.md` |
| Deploy an HTTP and PostgreSQL API without a broker | `references/recipes/http-sql.md` |
| Keep a table's legacy identity: string ids or a composite key, a string tenant claim and epoch-second times | `references/recipes/legacy-identity.md` |
| Preserve an existing FastAPI service's CORS, auth order, request body and response contract while adopting kernel transactions and telemetry | `references/recipes/brownfield-http-policy.md` |
| Read tailored service-owned scalar/DTO projections from a brownfield PostgreSQL schema while preserving contracts and verifying plans and benchmarks | `references/recipes/brownfield-read-projection.md` |
| Stage a service-owned PostgreSQL write function while legacy and new writers coexist | `references/recipes/staged-postgresql-write-functions.md` |
| Take over an existing Redis cache during a mixed-version deployment | `references/recipes/brownfield-redis-cache.md` |
| Take over a Redis Stream worker and preserve pending ownership | `references/recipes/redis-stream-consumer.md` |
| Preserve an existing command's transaction timing, failure and cancellation for external side effects | `references/recipes/brownfield-transaction-side-effects.md` |
| Read the first committed result and resume ordered dispatch | `references/recipes/durable-multi-step-dispatch.md` |
| Preserve Prometheus scrape contracts for HTTP services and workers | `references/recipes/brownfield-prometheus.md` |
| Take over an existing SQS primary and dead-letter worker | `references/recipes/brownfield-sqs-worker.md` |

## Rules

| Topic | File |
|---|---|
| Layers, dependencies and shared code | `references/rules/layering.md` |
| Time handling and serialization | `references/rules/time-and-serialization.md` |
| Routes, status codes, error codes and naming | `references/rules/api.md` |
| Tenant isolation, authentication and authorization | `references/rules/security.md` |
| Required tests per aggregate | `references/rules/testing.md` |

## Design decisions

Read `references/decisions.md` when a workflow points to it or when a choice is not settled by the rules: it records the reasoning the code alone does not show.

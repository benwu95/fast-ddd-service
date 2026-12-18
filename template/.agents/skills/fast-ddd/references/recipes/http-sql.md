# Recipe for an HTTP and PostgreSQL API without a broker

## When to use

Apply this recipe when deploying a generated service as an HTTP and PostgreSQL API, or operating its message transport in another process. Choose the factory in this recipe explicitly when deploying the API.

## Files to change

- `app/http_sql.py` adds the HTTP factory and a temporary, authenticated SQL smoke route.
- `.importlinter` adds the factory to the composition-root contract.
- The service keeps its existing dependency declarations, lock and Alembic revisions. Use the generated `app/wiring.py` hooks for HTTP routes and in-process domain events supported by this API.
- Read `references/rules/layering.md` and `references/rules/security.md` before wiring service routes and handlers.

## Steps

1. From the root of a freshly generated service, save the diff below and run `git apply <file>`. If the service customized `.importlinter`, add `app.http_sql` to `forbidden_modules` in `[importlinter:contract:composition]` while applying the Python file.

```diff
--- a/.importlinter
+++ b/.importlinter
@@ -63,4 +63,5 @@
     app.wiring
     app.main
+    app.http_sql
     app.consumer
     app.task_worker
--- /dev/null
+++ b/app/http_sql.py
@@ -0,0 +1,80 @@
+"""HTTP API composition for a service that runs PostgreSQL without a broker."""
+
+from collections.abc import AsyncGenerator
+from contextlib import AsyncExitStack, ExitStack, asynccontextmanager
+from uuid import UUID
+
+from fast_ddd.event_bus import EventBus
+from fast_ddd_adapter.controller import execute
+from fast_ddd_adapter.http_client import create_http_client
+from fast_ddd_adapter.infrastructure import configure, create_engine, create_session_factory
+from fast_ddd_adapter.observability import configure_logging, setup_telemetry
+from fast_ddd_adapter.orm import DomainEventModel
+from fast_ddd_adapter.session import current_session_provider
+from fast_ddd_port.auth import JwtVerifier, current_principal, require
+from fast_ddd_port.http import install_kernel, operation_id
+from fast_ddd_port.problems import HttpProblem
+from fast_ddd_port.settings import load_settings
+from fastapi import FastAPI
+from sqlalchemy import func, select
+
+from app.settings import Settings
+from app.wiring import wire_events, wire_http
+
+
+async def _count_events(organization_id: UUID) -> int:
+    statement = (
+        select(func.count())
+        .select_from(DomainEventModel)
+        .where(DomainEventModel.organization_id == organization_id)
+    )
+    result = await current_session_provider().session.execute(statement)
+    return result.scalar_one()
+
+
+def create_app() -> FastAPI:
+    settings = load_settings(Settings)
+    engine = create_engine(
+        settings.database_url,
+        application_name=f"{settings.service_name}:api",
+        lock_timeout_ms=settings.lock_timeout_ms,
+        statement_timeout_ms=settings.statement_timeout_ms,
+        idle_in_transaction_session_timeout_ms=settings.idle_in_transaction_session_timeout_ms,
+    )
+    session_factory = create_session_factory(engine)
+    jwks_http = create_http_client("jwks", base_url="", timeout=5.0)
+
+    @asynccontextmanager
+    async def lifespan(_: FastAPI) -> AsyncGenerator[None]:
+        with ExitStack() as process:
+            async with AsyncExitStack() as resources:
+                resources.push_async_callback(engine.dispose)
+                resources.push_async_callback(jwks_http.aclose)
+                configure_logging(settings.log_level)
+                telemetry = setup_telemetry(settings.service_name, settings.telemetry_exporter)
+                process.callback(telemetry.shutdown)
+                bus = EventBus()
+                configure(session_factory=session_factory, event_bus=bus)
+                wire_events(bus)
+                yield
+
+    app = FastAPI(
+        title=settings.service_name, lifespan=lifespan, generate_unique_id_function=operation_id
+    )
+    install_kernel(
+        app,
+        settings=settings,
+        verifier=JwtVerifier(settings.jwt, jwks_http),
+        engine=engine,
+        session_factory=session_factory,
+    )
+    wire_http(app)
+
+    @app.get("/_smoke/events", dependencies=[require("smoke:read")])
+    async def smoke_events() -> dict[str, int]:
+        organization_id = current_principal().organization_id
+        if organization_id is None:
+            raise HttpProblem("auth.permission_denied")
+        return {"eventCount": await execute(lambda: _count_events(organization_id))}
+
+    return app
```

2. Create the service lock and install the locked dependencies. Provision a PostgreSQL database and export `SERVICE_NAME`, `DATABASE_URL` (`postgresql+asyncpg://…`) and `JWT` as documented in `docs/template-operations.md`. Verify the issuer and final HTTPS JWKS endpoint against trusted provider metadata. Keep TLS verification enabled and use the endpoint directly without redirects. Set the audience and claim mappings for your identity provider. Leave `RABBITMQ_URL` unset for this API process.

   ```sh
   uv lock --python 3.13.12
   uv sync --frozen --python 3.13.12
   uv run --frozen fast-ddd-alembic upgrade heads
   uv run --frozen uvicorn --factory app.http_sql:create_app --host 127.0.0.1 --port 8080
   ```

   The migration command installs the existing kernel and service heads, including the kernel's PgQueuer schema. The HTTP process uses the session factory, event bus, JWT verifier and telemetry. It leaves `publisher` and `task_queue` unset when calling `configure()` from `fast_ddd_adapter.infrastructure`.

3. Check `/health/live` and `/health/ready` for HTTP 200. Send a bearer token with `smoke:read` and a valid organization UUID to the temporary SQL route. Obtain `ACCESS_TOKEN` from your identity provider with the configured audience and claim names. Use a disposable migrated database for this check.

   ```sh
   curl --fail http://127.0.0.1:8080/health/live
   curl --fail http://127.0.0.1:8080/health/ready
   curl --fail -H "Authorization: Bearer $ACCESS_TOKEN" http://127.0.0.1:8080/_smoke/events
   ```

   The smoke route returns `{"eventCount":0}` on a fresh database. It counts the token's organization in the migration-created `domain_event` table via `execute()` from `fast_ddd_adapter.controller`. Missing credentials return 401; missing permission or organization returns 403. Remove this route and its query after validating the composition.

4. Register only event handlers supported by the API's installed resources. For an existing transport such as SQS, use a separate entry point owned by that consumer, for example `python -m app.sqs_consumer` once your service implements it. Initialize its transport and runtime there. The API and the consumer each own their process resources and can be deployed independently.

   Add Redis or other SDK clients only for API capabilities that use them. Acquire a client in the API lifespan and register its close callback on the resource stack immediately. Share it through the service's wiring. For asynchronous client shutdown use `push_async_callback`, and for synchronous shutdown use `callback`. A pure external read can call the client directly from the adapter without `execute()`. Use `execute()` when the operation needs the kernel transaction or domain event boundary.

## Required tests

- Start the factory with PostgreSQL available and no `RABBITMQ_URL`. Verify live and ready return 200, the SQL route rejects missing credentials, and the authenticated result reflects only the token's organization.
- Stop PostgreSQL after readiness succeeds. Confirm ready returns 503 and live stays 200. Send SIGTERM to Uvicorn and verify graceful shutdown. Exercise the lifespan directly to assert the engine and JWKS client close and telemetry shuts down, including when wiring raises during startup. Verify the API creates no broker and starts neither a consumer nor a worker.
- Test the service's entry point and resource wiring, then run `make check`. The framework applies this patch in CI and runs these probes alongside the default three-role and template drift checks.

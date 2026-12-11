# Preserve an existing FastAPI service's HTTP policy

## When to use

Use this recipe when an existing FastAPI service adopts kernel transactions and telemetry.
Freeze the deployed app and the client SDK or HTTP client
versions before comparing them with the candidate. Record the runtime version and dependency
lock for each app. The reference test uses synthetic endpoints with the same workspace lock for
both apps. Run the equivalent cases against the deployed version's own lock when assessing an
actual upgrade.

For a new route that adopts the standard kernel HTTP contract, follow `references/rules/api.md`.
For independent HTTP and PostgreSQL deployment, see `references/recipes/http-sql.md`. For
service-owned tenant claims and identifiers, see `references/recipes/legacy-identity.md`.

## Files to change

- The service's HTTP factory and lifespan, where it owns tracing, the JWKS client, engine and
  session factory.
- The service's HTTP router or middleware and exception handlers, where CORS, authentication
  order, request body handling, errors and response headers are defined.
- Contract tests for the existing clients' path and method combinations. The runnable reference
  lives in `references/example/tests/template/brownfield_http_policy`. Its
  `references/example/tests/template/brownfield_http_policy/app.py` composes the ASGI apps.
  Its `references/example/tests/template/brownfield_http_policy/test_contract.py` drives them
  through ASGI with lifespan enabled.
  `references/example/tests/template/brownfield_http_policy/post-openapi-contract.json`
  pins the synthetic baseline's operation and reachable components. The reference suite
  runs without a broker or database.

## Steps

0. **Confirm and record the error contract.** Read the service repo's existing decision before
   proposing changes. If the affected routes have no recorded decision, ask the service owner
   whether to preserve their deployed error contract or adopt RFC 9457 for an agreed set of
   routes and middleware. Record the approved choice, scope, and baseline in the service repo.
   Follow that decision on subsequent changes. Revisit it only when the owner requests a change
   or the proposed work adds routes outside the approved scope.

1. **Capture the contract.** Pin status, full response bytes and stable headers for a fixed set
   of requests. Preserve the order and multiplicity of repeated values when comparing headers.
   Check per-request trace IDs separately. Save the selected OpenAPI operation ID and operation
   plus the components reached by its references. Version that snapshot separately from the
   app factories so a change shared by both apps still fails the contract check. If the clients
   use a generated SDK, also
   exercise its serialization and response handling in the pinned client version.
2. **Keep the service's request policy.** The sample authenticates a matched route through an
   `APIRoute` wrapper before FastAPI reads or validates its body. Its callback uses `verify(token)`
   on `fast_ddd_port.auth.JwtVerifier` and routes auth exceptions to its own renderer. CORS handles
   preflight independently, and a route miss uses the existing routing response. Keep the
   service's authorization checks and public route settings at the same scope. The fixture's
   schema endpoint is public for comparison. Its PUT demonstrates byte-for-byte passage of
   multipart framing through a legacy endpoint. The sample's `X-Record-Id` carries the ID as
   ASCII percent-encoded UTF-8. An existing form/file endpoint should retain
   its parser, request limits and corresponding tests.
3. **Install the kernel scopes and transaction explicitly.** The sample binds `trace_scope(trace_id)`
   from `fast_ddd.context` around the HTTP request. After auth succeeds, install
   `principal_scope(principal)` from `fast_ddd_port.auth`,
   `unit_of_work_context(user=principal.user, organization_id=principal.organization_id, trace_id=trace_id)`
   from `fast_ddd.context`, and `session_provider_scope(provider)` from `fast_ddd_adapter.session`,
   where the provider is a new `SessionProvider(session_factory)` for that request. Call
   `execute(operation)` from `fast_ddd_adapter.controller` inside the route's service command
   boundary and await it before returning the response. The wrapper is scoped to non-streaming
   handlers. Place any streaming work in an explicit context with the lifetime it requires.
4. **Keep exception translation and HTTP rendering separate.** A known DBAPI error raised by
   the operation goes through the adapter's domain translation. The provider commits as
   `execute(operation)` leaves its transaction scope. A DBAPI error raised there reaches the
   caller in its original form. Both paths roll back and close the session. Install handlers
   that match the service's selected HTTP contract. In the fixture both faults render the
   existing 500 body, while the service receives `LockConflict` from the operation and `DBAPIError`
   from commit. The tests inject the same SQLSTATE at both boundaries using a controlled session.
5. **Keep audit telemetry and lifecycle under service ownership.** Compose
   `build_telemetry(service_name, exporter)` from `fast_ddd_adapter.observability` and give its
   tracer and meter providers to the app's instrumentor. Keep one lifespan owner. The sample's
   exit stack closes the JWKS client, disposes the engine, then shuts down telemetry. The service
   logger emits an allowlist of method, matched route template and response status after the
   principal scope exits. `JsonFormatter` from `fast_ddd_adapter.observability` adds the current
   trace ID. Omit raw request URLs, headers, bodies, exception values and claims from audit log
   fields. Configure telemetry header capture separately. The sample passes explicit patterns
   matching no header names to prevent default capture from environment settings.
6. **Apply only the approved representation changes.** For routes that retain the legacy contract,
   keep the renderer, wire assertions, and fixed OpenAPI snapshots established in step 1.
   For routes approved to adopt RFC 9457, adapt the service-owned handlers and any approved
   middleware responses through `problem_response(problem)` from `fast_ddd_port.problems`.
   Use a kernel revision that includes `fast_ddd_port.problems.http_status_problem(status)` for
   generic HTTP errors. Follow the paired release or Git pin instructions in
   `docs/template-operations.md`. Preserve the service's routing,
   authentication order, CORS decisions and protocol headers. Test the selected media type,
   matching body and HTTP status, OpenAPI, clients, and probes for each approved entry point.
   Use the upgrade matrix in `docs/template-operations.md` to plan the client rollout.

## Required tests

Run the reference from the root of the framework workspace:

```sh
uv run --frozen --package example-service pytest example/tests/template/brownfield_http_policy
```

Run the shipped copy from the root of a generated service with its environment and lock present:

```sh
make kernel-version
scratch=$(mktemp -d)
cp -R .agents/skills/fast-ddd/references/example/tests/template/brownfield_http_policy "$scratch/"
uv run --frozen python -m pytest "$scratch/brownfield_http_policy"
```

- `test_http_contract_matrix` compares the full body, status and stable headers of both ASGI
  apps against explicit expectations. Its cases include PUT preflight, multipart and bodyless
  PUT, required JSON including omitted body, empty bytes, top-level null and malformed JSON,
  invalid and expired JWT with a competing parse failure, unmatched routing and repeated Vary.
  `test_wire_capture_distinguishes_repeated_vary_lines` also checks repeated and combined
  Vary fields on separate ASGI responses.
- `test_schema_and_renderer_drift_are_independent` selects POST at `/records/{record_id}`.
  It compares both app schemas to the pinned operation and components independently of the 422
  wire response. Controls change the operation ID, inline schema, nested component or renderer,
  including the same nested component change in both apps. The selector follows local component references in the
  fixture. Extend it for other document relationships required by the real SDK.
- `test_execute_translates_operation_errors_and_leaves_commit_errors_to_the_service` observes
  which exception reaches the renderer, rollback and close ordering, and commit before success.
- `test_audit_keeps_current_route_status_and_trace_without_credentials` verifies serialized
  audit records and correlates them with response headers and request spans. It checks a success,
  an auth rejection and a route miss using synthetic credential markers.
- `test_lifespan_releases_jwks_then_engine_then_telemetry` observes cleanup of the fixture's
  transport, engine and span exporter. Test the actual service's corresponding resources in its
  deployment environment.

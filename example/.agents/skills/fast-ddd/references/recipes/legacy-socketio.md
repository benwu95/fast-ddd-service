# Recipe: Adopt an existing Socket.IO contract

## When to use

Add this recipe when the service must keep an existing Socket.IO contract. Record the deployed
path, namespaces, transports, authentication, join and disconnect events, room identifiers, ACKs,
event names, and exact payloads before changing the service. Capture local and remote delivery for
each deployed SDK version while the publisher is healthy and while Redis rejects PUBLISH. For
new clients that can use the kernel's RabbitMQ and WebSocket contract, use
`references/recipes/realtime-push.md`.

## Files to change

- Start with `references/example/tests/template/legacy_socketio/endpoint.py` for service-owned
  Socket.IO and HTTP composition and `references/example/tests/template/legacy_socketio/sender.py`
  for same-server and external sender injection. Replace the sample identity verifier and room
  catalog with the service's existing checks. Keep Socket.IO imports in the adapter and port.
- Use `references/example/tests/template/legacy_socketio/command.py` to stage a notification at
  the transaction boundary and `references/example/tests/template/legacy_socketio/contract.py`
  to capture the service's wire fields before the transaction ends.
- Declare the selected Socket.IO SDK, Engine.IO, Redis and WebSocket implementation in the
  service's dependencies. Copy the narrow boundary in
  `references/example/tests/template/legacy_socketio/sdk.py` and
  `references/example/tests/template/legacy_socketio/sdk.pyi` with the adapter. Keep strict
  Pyright and recheck the boundary when updating either SDK.

## Steps

1. **Preserve the wire and authorization.** Use the existing Socket.IO path and namespace on
   both handlers and sends. Resolve tenant and permissions from verified identity, then use
   the service's trusted room owner lookup to authorize each join and write. Require a live
   transport when authentication completes. Return a joinable namespace only after successful
   verification. On the pinned SDK, explicitly refuse cancelled or failed authentication so
   pending membership is released. A raw room must
   have one unambiguous owner within the namespace and must be distinct from Socket.IO's
   private SID rooms. Resolve namespace or room collisions before sharing a Redis channel.
   Copy the existing ACK and payload fields exactly. Restrict origins and preserve the service's
   session expiration and permission change policy. In a multi-worker polling deployment, the
   load balancer must keep each polling session on its original worker. [Socket.IO scaling](https://python-socketio.readthedocs.io/en/stable/server.html#horizontal-scaling)
2. **Bind the producer at composition.** For a worker that hosts this namespace, inject a sender
   using the same `AsyncServer` that owns its rooms. Its Redis manager delivers to local members
   before publishing to the shared Redis channel. For a process with no Socket.IO server, inject
   a write-only manager using the same channel. Restrict that channel's Redis publish and
   subscribe permissions to trusted workers for this service. Keep the send timeout around the
   entire SDK call. The sample accepts Redis and Redis-over-TLS URLs.
3. **Register the send in the transaction.** Use `current_session_provider()` from
   `fast_ddd_adapter.session` and register `after_commit()` with immutable inputs inside
   `execute()` from `fast_ddd_adapter.controller`. Only outer commit selects this hook. Record
   ordinary hook failures and keep the persisted result. When the legacy service propagates
   post-commit exceptions to the caller, use the service-owned transaction boundary in
   `references/recipes/brownfield-transaction-side-effects.md`.
4. **Own the lifecycle.** Stop accepting work and drain active requests before leaving the
   endpoint's resource context. Close transports and shut down the server, stop and wait for
   the manager listener, and close PubSub and the Redis pool. Also close external write-only
   managers and test clients' HTTP sessions. The sample pins SDK behavior: its manager reuses
   a service-owned pool and PubSub when the SDK retries. Close Engine.IO transports without
   waiting for each close packet to drain after admission stops. A polling peer can be between
   requests or gone. Cancel and await the endpoint's remaining Engine.IO tasks, including
   heartbeats already scheduled for disconnected clients. Recheck the SDK's reconnect and
   shutdown paths before changing versions.
   Set the send and shutdown budgets to fit the deployed server's heartbeat and drain policy.
5. **Compare three observations per case.** Record the producer's return or exception and
   retry logs, Redis acceptance or rejection, and distinct client receipts. With the sample's
   `python-socketio` 5.18.1, the Redis manager logs a retry, then gives up and returns normally
   after the second PUBLISH rejection. A return from `emit()` and even an accepted Redis PUBLISH
   can occur without a client receipt. The sample uses real Redis ACL command denial on an
   isolated publisher account while retaining subscription. Repeat the comparison against each
   deployed SDK before switching production traffic.

## Required tests

Run the canonical suite from the framework's `example/` directory with Docker available.

~~~sh
uv run --frozen python -m pytest -c pytest.ini -q tests/template/legacy_socketio
uv run --frozen pyright --project pyrightconfig.json tests/template/legacy_socketio
~~~

From a generated service, install the sample's optional test dependencies and copy its package.
Add the service's actual server dependencies to its runtime group when adopting the adapter.

~~~sh
uv add --dev 'python-socketio[asyncio-client]==5.18.1' 'python-engineio==4.15.1' \
  'redis==7.4.0' 'wsproto==1.3.2'
make kernel-version && (
  scratch=$(mktemp -d) || exit
  trap 'rm -rf "$scratch"' EXIT
  cp -R .agents/skills/fast-ddd/references/example/tests/template/legacy_socketio "$scratch/"
  uv run --frozen python -m pytest -c pytest.ini -q "$scratch/legacy_socketio" &&
    uv run --frozen pyright --project pyrightconfig.json "$scratch/legacy_socketio"
)
~~~

The worked example uses two localhost Uvicorn instances on one isolated Redis channel and an
independent PostgreSQL observer connection. Reproduce actual connect, join, and disconnect on
both transports, including missing credentials, forbidden rooms and cross-tenant joins. In each
transport, check each worker and PUBLISH result with actual client receipts.

| Producer path | Redis accepts PUBLISH | Redis denies PUBLISH twice |
| --- | --- | --- |
| Server hosting the target client | One receipt | One local receipt, SDK logs retry and give-up |
| Server on another worker | One receipt | No remote receipt, SDK logs retry and give-up |
| External write-only manager | One remote receipt | No remote receipt, SDK logs retry and give-up |

Check that the original Redis listener still receives after the denial is removed. The HTTP case
asserts no send before commit, visible PostgreSQL data when the hook sends, and no row or event
after rollback. A stalled send tests the hook timeout with committed data still visible. Close the
test clients and workers, then check the listener tasks, Redis connections, and client sessions.
Run the service's usual checks after applying the recipe.

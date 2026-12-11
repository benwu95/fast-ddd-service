# Take over a Redis cache during a mixed-version rollout

## When to use

Use this recipe when an existing release and its replacement will serve at the same time, or
when rollback must read entries the replacement wrote. Capture the deployed Redis database or
cluster, key construction and tenant or viewer scope, raw values, expiration mode and units,
fill conditions, and every invalidator. Capture the old HTTP status, body, media type and
authorization policy for those same inputs. Reproduce the capture in an isolated copy of the
old system with sanitized fixtures.

The worked example uses a tenant-qualified Redis string key, compact JSON with ASCII escapes,
a 120-second expiration, SET NX EX on a successful miss, and DEL after a PostgreSQL commit.
It serves tenant-wide reports and reports whose grants can change while the cache is warm.
Use your old policy for each of those decisions. If samples from both releases cannot be read
safely with the old contract, use the compatibility or versioned-key rollout in step 5.

## Files to change

- Define the cache lookup result and protocol in the read-through use case's layer. Implement
  the protocol and keep the Redis client, key builder and bounded codec in a service-owned adapter.
  Use the existing client and timeouts where possible. Own client acquisition and closure in
  the process that uses it, as in `references/recipes/http-sql.md`.
- Keep tenant scope and source authorization in the service's controller and repository.
  Follow `references/rules/security.md` and `references/rules/layering.md`. Use `execute(operation)`
  from `fast_ddd_adapter.controller` for the service's existing PostgreSQL transaction boundary.
  Release database resources before a Redis call where the existing consistency contract permits it.
- Keep the existing HTTP renderer in the port. The sample injects the renderer into the
  read-through operation through the controller. The operation can read origin data or fill a
  miss after rendering without importing HTTP types into the adapter. The example starts in
  `references/example/tests/template/brownfield_redis_cache/test_mixed_versions.py`
  and the cache adapters are in `references/example/tests/template/brownfield_redis_cache/cache.py`.
  Both fixture versions use the kernel's `install_problem_handlers(app)` from
  `fast_ddd_port.problems` and share an [RFC 9457](https://www.rfc-editor.org/rfc/rfc9457.html)
  `application/problem+json` error contract.

## Steps

1. **Freeze the shared contract.** Run each reader against values produced by the other release's
   deployed writer, including cached `null`, false, zero, the empty string, non-ASCII text and
   nested values where supported. Compare the raw bytes and HTTP responses with the legacy
   baseline. Test empty or malformed bytes separately from a missing key. Capture remaining TTL
   with PTTL and the expiration deadline with PEXPIRETIME when supported. Check persistent keys
   separately from expiring keys. Use the actual key components, Redis data type, serialization
   options, expiration mode and fill conditions in both releases. [Redis expiration commands](https://redis.io/docs/latest/commands/pexpiretime/)
2. **Authorize before serving cached data.** Derive the tenant and any viewer scope from the
   authenticated context and check it against the requested resource. A tenant-wide payload can
   use a tenant-qualified key when all authorized callers see the same bytes. Where authorization
   can change, query the current authoritative scope before touching Redis. Exercise revocation
   against an already warm key. If output also varies by user or permission, partition by the
   verified scope or cache only a representation safe to share and apply the existing policy
   on every response. Apply the same checks on fallback. Preserve stronger in-flight revocation
   guarantees if the service has them.
3. **Bound the decoder and exercise the real HTTP encoder.** Read raw bytes with client-side
   decoding disabled. A Redis missing response maps to miss and a decoded JSON `null` maps to
   hit carrying `None`. Keep unsupported data and client command or connection errors as
   distinct results. Define byte, nesting and numeric bounds from the actual common format.
   The adopted adapter caps raw bytes at 4 KiB and depth at 16, accepts JSON primitives (including
   bounded lists and string-keyed maps), and rejects non-finite numbers. Use a data-only parser
   with no object hooks, class resolution or dynamic imports. Treat other formats as unsupported
   until a safe decoder and bidirectional compatibility have been demonstrated. Run the value
   through the endpoint's actual encoder, with its real response model and encoder options.
   A JSON string containing an escaped lone surrogate can parse as `str` but fail the sample's
   UTF-8 response encoding. Return the rendered response used by that check.
4. **Preserve fallback, fill and invalidation policy.** The adopted version reads origin for a miss,
   unsupported value, GET error or cached output-encoding error. It fills only a confirmed miss
   after successful origin lookup and encoding, and only if the new entry is inside the common
   cache envelope. A warm read leaves the entry and its expiration in place. A malformed entry
   or failed GET does not authorize repair, replacement or expiry refresh. The adopted version
   returns a valid origin response when an optional fill fails and preserves the service error if
   the origin cannot be rendered. The legacy adapter keeps its original decoder and propagates
   Redis command errors to the port's error handling. Use the deployed legacy release's observed
   response and I/O counts as the fault baseline during rollout and rollback. Record result and
   I/O counts without logging raw protected values. Keep legacy invalidation on the deployed
   write and commit boundary, including jobs, bulk changes and retries. Preserve the service's existing post-commit DEL failure
   handling and verify how stale reads recover. NX protects against overwriting a peer fill.
   A reader that loaded before a concurrent invalidation can still fill afterward. Retain
   the existing version or fencing mechanism where freshness requires it. [Redis SET](https://redis.io/docs/latest/commands/set/)
5. **Roll out and rehearse rollback.** Start with the original writer active. Run the old-reader
   → new-writer and new-reader → old-writer checks before enabling any new writer on the shared
   key. Alternate cold fills and cross-version warm reads on the same key. Update PostgreSQL
   through the old write path, run its invalidator, recompute through the old reader and re-read
   through the new reader. Roll back to the old release with a new entry still present. For an
   incompatible format, deploy readers that can read the intended formats before switching any
   shared writer, or use distinct versioned keys. Plan invalidation across every active namespace,
   including writes from rollback versions. Ensure a rollback target can read its namespace
   safely and bring it current before traffic returns, then retire old readers, writers and keys
   after the rollback window.

## Required tests

Run the worked example with Docker. From the framework's `example/` directory:

~~~sh
uv run --frozen python -m pytest -c pytest.ini -q -s tests/template/brownfield_redis_cache
~~~

From an isolated generated service with a valid lockfile and Docker:

~~~sh
make kernel-version
scratch=$(mktemp -d)
cp -R .agents/skills/fast-ddd/references/example/tests/template/brownfield_redis_cache "$scratch/"
uv run --frozen --with redis==7.4.0 python -m pytest -c pytest.ini -q -s "$scratch/brownfield_redis_cache"
~~~

Run the shared cold, warm and authorization cases against both deployed releases, with the
deployed Redis and PostgreSQL versions and representative keys and values. Verify failure cases
against each release's observed baseline or approved policy. The adopted rows below show the
new adapter's policy. Include legitimate legacy shapes outside the chosen cache envelope and
cases where the origin itself fails encoding. Run the service's usual checks after applying the recipe.

| Sample request | Redis GET / SET | Scope SQL / origin SQL | Expected response and write condition |
|---|---|---|---|
| Tenant-only cold / warm | 1 / 1, then 1 / 0 | 0 / 1, then 0 / 0 | Same response. Successful compatible fill on the cold miss. |
| Revocable scope cold / warm | 1 / 1, then 1 / 0 | 1 / 1, then 1 / 0 | Same response. Re-check scope for both paths. |
| Cross-tenant / revoked scope | 0 / 0 | 0 / 0 for tenant mismatch, 1 / 0 for revoked scope | Deny before Redis. |
| Adopted: unsupported value / cached encoder failure / server GET failure | 1 / 0 | 0 / 1 on tenant-only requests | Return encoded origin data and leave Redis state in place. |
| Adopted: Redis connection failure before sending GET | 0 / 0 at the server | 1 / 1 on the sampled revocable route | Verify current scope and return encoded origin data. |
| Adopted: miss and origin encoder failure | 1 / 0 | 0 / 1 | Return the service error. Leave the key absent. |
| Adopted: Redis rejects the fill after a miss | 1 / 1 attempted | 0 / 1 | Return the encoded origin data. Leave the key absent. |

`test_alternating_releases_preserve_the_legacy_contract` compares six sample values in both
writer directions, including raw bytes, exact expiration deadlines and HTTP output. It exercises
old invalidation, recomputation and rollback. `test_current_scope_is_checked_before_cache` and
`test_tenant_isolation_precedes_cache_lookup` check that a warm entry cannot bypass authorization.
`test_legacy_invalidation_observes_committed_data` checks that a separate PostgreSQL connection
can read the updated value when the legacy writer sends `DEL`.
`test_invalid_cache_value_falls_back_without_repair`,
`test_redis_command_failure_falls_back_without_write`,
`test_redis_connection_failure_keeps_current_scope` and
`test_unencodable_source_is_not_cached` exercise distinct fallback paths.
`test_oversized_source_is_served_without_cache_fill` and
`test_miss_fill_cannot_overwrite_peer` check the fill boundary.
`test_fill_failure_returns_rendered_origin` checks a fill that Redis rejects.

The fixture compares Redis INFO commandstats before and after each isolated operation. Samples
count server-observed commands, so a connection failure before sending GET has zero server
calls. Count client attempts separately when evaluating retries in your service. SQL counts
come from `count_statements(engine)` in `fast_ddd_adapter.testing`, with scope queries and
origin reads reported separately. Keep fixture setup, measurement commands and invalidation
outside the cold/warm read totals.

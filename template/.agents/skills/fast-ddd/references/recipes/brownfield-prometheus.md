# Preserve a Prometheus scrape during migration

## When to use

Use this only when an existing HTTP service or worker must keep serving a Prometheus
target. Leave kernel OpenTelemetry instrumentation and exporters in place. For a new
deployment use the existing telemetry pipeline. Check that the Collector and the direct
scrape do not feed the same series twice.

Before changing the service, capture the owner's approved scrape with synthetic
credentials and known deliveries. Record method, path, challenge, status, media type,
compression negotiation, family types, exact label sets, bucket boundaries and when
each sample changes. Replay the same inputs on both versions. The fixture below defines
one synthetic baseline. Replace it with the approved contract independently of the new
instrumentation.

## Files to change

- Add `prometheus-client==0.26.0` to the adopting service's dependencies and lock.
- In the service bootstrap and HTTP or worker health app factory, adapt
  `references/example/tests/template/brownfield_prometheus/metrics.py`. Supply credentials
  from service settings. Preserve the existing authentication scheme, route precedence
  and error format following `references/recipes/brownfield-http-policy.md`.
- Instrument the worker delivery boundary and configure its process supervisor.
  Keep the service's durable deduplication and transaction rules. The fixture's
  sequential in-memory set only supplies repeatable deliveries for this test.

## Steps

1. Create one Metrics instance per independent single-process target. Pass it to the
   middleware, worker and scrape route. Two factories sharing a target receive the same
   instance, including its pool. Never register another copy of the families on that
   registry. Scrape a shared target only once per interval.
2. In the sample, the ASGI wrapper counts non-scrape HTTP requests before route
   authentication, through the final send, decrementing in finally on error or cancellation.
   Exclude `/metrics` itself using the router's app-relative path. The example uses
   Starlette's internal get_route_path helper, so rerun the mount test on upgrades.
   Authenticate before collecting or compressing. Use a synchronous FastAPI route
   to keep file reads and compression off the event loop. Missing or wrong
   Bearer credentials yield 401 with a Bearer challenge. Authorized GET yields 200 with
   `text/plain; version=1.0.0; charset=utf-8` and `Vary: Accept-Encoding`. This example
   accepts an explicit bare gzip token or sends plain text. Retain the deployed negotiator
   for quality weights, wildcards and other formats. Avoid double compression.
3. Count deliveries before duplicate suppression. Count DONE after successful processing,
   FAILED on a handler exception, and observe elapsed seconds once per executed handler.
   A repeat of a completed key increments attempts alone. Keep failures retryable.
   The sample uses a controlled clock to exercise inclusive bucket edges.

   | Sample | Labels or buckets | Expected change |
   |---|---|---|
   | `worker_attempts_total` | none | 16 successes, one failure and two repeats add 19 |
   | `worker_results_total` | result | DONE adds 16 and FAILED adds 1 |
   | `worker_duration_seconds` | le = 0.1, 0.25, 0.5, +Inf | cumulative 0, 16, 17, 17 with count 17 and sum 2.5 |
   | `http_in_progress` | none | return to zero after requests finish |
   | `db_connections` | state = used or idle | read the pool at collection time |

4. Bind used and idle callbacks to the actual QueuePool. A checkin event may run
   before the return completes. Drain handlers, check zero outstanding loans, dispose
   the engine and take the last scrape from the still-running observation endpoint.
   Probe the original pool directly throughout, since disposal can replace the engine's
   pool. Rebind metrics if the service replaces its pool while still running.
5. For [multiprocess mode](https://prometheus.github.io/client_python/multiprocess/),
   give each deployment generation a fresh private directory. Export
   `PROMETHEUS_MULTIPROC_DIR` before any Python import. All workers for one target
   write there. Registry isolation does not separate targets sharing files.
   Mount a MultiProcessCollector on a fresh empty registry per scrape and use livesum
   for in-flight requests. Have the supervisor call `mark_process_dead` after each
   worker exits, including crashes. Keep counter and histogram files until the whole
   generation stops, then retire its directory. Never wipe a running peer's files.
   Gauge callbacks cannot aggregate process-local pools in this mode. For live pool
   gauges, run one process per independently scraped target or keep the existing
   per-process telemetry path.
6. Compare deltas after each step, allowing for counter resets only at known restarts.
   If moving the counting point, revise throughput, failure-rate denominators and retry
   alerts. For label or bucket changes update dashboard selectors, grouping, recording
   rules, latency quantiles and alert thresholds before switching targets. Check target
   discovery, credentials and missing-series alerts. Keep the old target available for
   rollback until the comparison passes.

## Required tests

From the framework's `example/` directory, run
`uv run --frozen python -m pytest -c pytest.ini tests/template/brownfield_prometheus`.
Start with multiprocess mode unset. The test launches its own workers.

In a disposable generated service, run the same package from the shipped copy.

~~~sh
uv add prometheus-client==0.26.0
make kernel-version && (
  scratch=$(mktemp -d) || exit
  trap 'rm -rf "$scratch"' EXIT
  cp -R .agents/skills/fast-ddd/references/example/tests/template/brownfield_prometheus "$scratch/"
  uv run --frozen python -m pytest -c pytest.ini "$scratch/brownfield_prometheus" &&
  uv run --frozen pyright --project pyrightconfig.json "$scratch/brownfield_prometheus"
)
~~~

- `test_scrape_wire` checks both denials and decompresses raw HTTP bytes against identity.
- `test_mounted_scrape_excludes_itself` verifies zero at idle under a mounted path.
- `test_failed_key_can_succeed_on_retry` exercises a failure, recovery and duplicate
  of the same key. Only the first two deliveries invoke the handler.
- `test_delivery_contract` compares every sample after success, failure, each repeat and
  worker closure. Compare creation timestamps for stability within a run only.
- `test_two_factories_and_pool` holds a real SQLite connection in a QueuePool. Confirm
  used/idle pairs 1/0, 0/1 and 0/0 with shared and isolated factories. Repeat against
  the deployed pool and driver before cutover.
- `test_two_processes` checks both workers see 2 then 0, the intermediate 1, live file
  cleanup and retained counters, then repeats with a new directory.

Run the adopting service's normal `make check` with its own contract tests.

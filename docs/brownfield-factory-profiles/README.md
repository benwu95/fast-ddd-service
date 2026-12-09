# Stable factory profiles for phased adoption

Use this example when an existing FastAPI service needs to keep its published routes stable while adopting features in stages. The example serves synthetic data and uses public routes. Apply the profile pattern at your service's composition entry point and keep its existing authentication and lifespan wiring.

## Run the example in a generated service

Start with a Copier-generated service that has a development lock and environment. Set `FACTORY_PROFILE_EXAMPLE` to the absolute path of this directory and run these commands from the generated service root. The two files add an independent factory and its tests.

```sh
cp "$FACTORY_PROFILE_EXAMPLE/factory_profiles.py" app/factory_profiles.py
cp "$FACTORY_PROFILE_EXAMPLE/test_factory_profiles.py" tests/test_factory_profiles.py
uv run --frozen python -m pytest tests/test_factory_profiles.py
make typecheck
```

The framework's Copier test copies those same files into an isolated service and checks that a mixed-case environment variable does not affect the default-value assertion. The sample tests use in-process ASGI requests and start without a database, broker, or JWKS server. The factory uses the kernel's Problem handlers for HTTP errors.

## Freeze the existing route contract

Before adding a flag, record each supported legacy profile's explicit list of enabled features. Capture the real factory's public OpenAPI operations as fixed method/path pairs and retain its existing HTTP tests. The example pins these three profiles.

| Profile | Expected public operations |
| --- | --- |
| `LEGACY` | `GET /orders` |
| `WITH_EXPORT` | `GET /orders`, `POST /orders/export` |
| `ALL_CURRENT` | `GET /orders`, `POST /orders/export`, `GET /orders/history` |

The history route is available before the export stage and sits outside the legacy profile. Add export to the feature list and to the profile that adopts it. The all-current profile derives its flags from that list. Its expected operations are written independently in the contract test. The legacy profile keeps its explicit flags and its fixed route and response assertions. Apply the same approach to each deployed profile whose contract you maintain. The sample inventory covers operations published in OpenAPI. Keep separate HTTP contract assertions for intentionally unlisted routes and use the [HTTP policy recipe](../../template/.agents/skills/fast-ddd/references/recipes/brownfield-http-policy.md) for request and response behavior beyond the route inventory.

## Extend settings and runtime resources

`AdoptionRuntime` keeps the generated `Runtime` fields in order and appends `metrics` using `field(default=None, kw_only=True)`. Existing positional calls still bind to the same fields. Callers with a metrics sink pass `metrics=...`. The sample sink is a callable with no shutdown step. Register cleanup with the runtime's existing closers when adopting a resource that needs it.

`AdoptionSettings` declares `adoption_export_limit: int = Field(default=100, ge=1, le=1000)`. The assignment makes the default visible to static type checkers. The export route uses the validated settings value. The tests exercise an omitted constructor argument, both valid bounds, and values beyond each bound. The field belongs to the opt-in settings class. [Python dataclasses](https://docs.python.org/3.13/library/dataclasses.html#re-ordering-of-keyword-only-parameters-in-init) · [Pydantic fields](https://pydantic.dev/docs/validation/latest/concepts/fields/#the-annotated-pattern)

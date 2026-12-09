# Reproducible brownfield API and worker builds

Use this worked example when a brownfield service has an API and a worker with different Python packages or OS attachments. Start with the service's own `pyproject.toml` and `uv.lock`. This fixture uses a synthetic document and a loopback readiness endpoint. A production service supplies its real API and queue entrypoints and the helpers they import.

## Run the recipe

Use Python 3.13.12, uv 0.13.1, Bash, Git, curl, and Docker with Buildx and a local Docker engine that supports the chosen Linux platform. The test commands use public HTTPS sources. Temporary project directories, container names, and image tags are unique to each invocation. The lock check chooses its own temporary uv project and virtual environment.

```sh
cd docs/brownfield-worker-builds
bash check-lock.sh
bash smoke.sh linux/arm64
bash smoke.sh linux/amd64
```

To re-run from a mirror, supply a directory containing the three files listed in [external.sha256](external.sha256). Docker verifies the same SHA-256 values with either source.

```sh
BROWNFIELD_ARTIFACT_DIR=/path/to/attachments bash smoke.sh linux/arm64
```

The smoke script builds both targets and runs their default commands. It checks PID 1's UID, installed package versions, and the installed kernel commit. The API answers a public loopback health probe. The worker runs jq against [fixture.json](fixture.json), loads and rasterizes text with the expected font in Pillow, and becomes healthy only after the fixture succeeds. The script then calls the API with both SDKs, stops both roles with an eight-second grace period, checks exit 0, and inspects the stopped containers for workspace removal. Finally it flips one byte in each attachment in turn and verifies BuildKit rejects that file at the checksum step.

## Check the lock and separate the roles

The supported configuration resolves httpx 0.28.1 and httpx2 2.13.1 together. The intentionally failing case adds `httpcore==1.0.7` to the worker group. Its h11 requirement `>=0.13,<0.15` conflicts with `httpcore2==2.13.1` requiring `h11>=0.16`. uv resolves dependency groups together. A group selects a subset for installation. For mutually incompatible roles, a shared lock requires explicitly modeled group conflicts where applicable, or separate locked projects. [uv dependency groups](https://docs.astral.sh/uv/concepts/projects/dependencies/#dependency-groups)

Run both `uv lock --check` and a clean `uv sync --frozen`. The first checks the project against the lock. The second proves the locked dependencies are available and install into a new environment. The metadata probe uses a separate, valid lock containing a direct h11 wheel URL. It checks the same lock with `--check --upgrade-package h11` first offline with an empty cache, then with the complete source. Forcing the metadata read matters because a plain `--check` can validate unchanged requirements from the lock. The script checks that both project locks retain their original bytes and confirms the direct wheel installs. The example also pins the Git kernel's build dependencies and hashes via `build-constraint-dependencies`. [uv locking and syncing](https://docs.astral.sh/uv/concepts/projects/sync/) · [uv build dependency hashes](https://docs.astral.sh/uv/concepts/projects/build/#project-build-dependency-hashes)

| Installation | uv selection | Entrypoint |
|---|---|---|
| Dev | `uv sync --frozen --group worker --no-editable` | `python -m pytest -q test_runtime.py` |
| `api` target | `uv sync --frozen --no-dev --no-editable` | `python -m api` |
| `worker` target | `uv sync --frozen --no-dev --group worker --no-editable` | `python -m worker` |

Apply the split only to a service that needs it. Its Dockerfile should copy each role's real module and shared helper with an explicit allowlist in `.dockerignore`. For external tools, keep an architecture-specific version and digest, validate all downloaded bytes before installation, and copy only the verified runtime files into the final target. Run the final image with its default CMD to detect omissions in the build context. Prefer an exec-form CMD and let the process own and clean up its temporary workspace. [Dockerfile reference](https://docs.docker.com/reference/dockerfile/)

## Build provenance

- Service template reference and pinned kernel source commit for this run were both `6315c1eb400016bd57b21e2fcbea9fbfa6bfa2e9`. The fixture is a standalone project. In a Copier-generated service, record the actual template commit separately from the explicit kernel pin and its resolved PEP 610 commit. Follow the [template provenance commands](../../template/docs/template-operations.md#以指定的-git-commit-重建).
- Python 3.13.12, uv 0.13.1, kernel 0.1.0, and [uv.lock](uv.lock) SHA-256 `ba8fe8f0cdbd579669f118c289dfb100611500c75159a1553cc8841bb4c83584`. The lock contains exact package and build dependency versions, wheel and source hashes, and the resolved kernel Git commit.
- The [Dockerfile](Dockerfile) pins the Python builder, Python slim runtime, and uv image index digests. For this matrix their Linux platform manifests are below.
- [external.sha256](external.sha256) gives each jq 1.8.1 architecture digest and the DejaVu 2.37-8 Debian package digest shared by both platforms. The worker loaded `/usr/local/share/fonts/DejaVuSans.ttf`, resolved **DejaVu Sans / Book**, and rendered the fixture with font SHA-256 `57f73e11f51999432bf7ab22ce55b6f945d5eca1bf824404cfa9ec2e3718c84e`. [jq 1.8.1 release](https://github.com/jqlang/jq/releases/tag/jq-1.8.1) · [Debian DejaVu packages](https://deb.debian.org/debian/pool/main/f/fonts-dejavu/)

| Base index | Linux arm64 manifest | Linux amd64 manifest |
|---|---|---|
| Python builder | `sha256:708b9f460f702f31d34a7475abf0c0e129f68f64b2492c1a8b56e406921b5618` | `sha256:3f40229bef487d018a5449f288bbdf4180f9c69496b2e2d42d7c6fdb6a62352b` |
| Python slim runtime | `sha256:38c55d91fcc578329971016dbe8dc059f37289984ed1c5835c05b36b3e1b6abb` | `sha256:f1fbe55d40a15f6b118d8688b2c762bb57309b96c30d561435e91a13fd97780c` |
| uv | `sha256:c4ca260ce2a921fb9ea59c6619d4c88c34990b4272524115ab61a70b647d2755` | `sha256:9a853e40f2eb00f980d265a84fba919dc38ff17750197e7f13c055e4e2f12edd` |

## Verified matrix

The SDK contract smoke compares HTTP status, content type and JSON body from the same API process. The dev run covers the lock check, frozen sync, and pytest. The image rows cover successful default startup, non-root UID, health, stop, and cleanup. The worker rows also cover the fixture and checksum rejection. Image digests are Buildx `containerimage.digest` values from the recorded builds. Re-running produces its own image digest to retain with the results. [Buildx build metadata](https://docs.docker.com/reference/cli/docker/buildx/build/#write-build-result-metadata-to-a-file---metadata-file)

Docker Desktop 4.74.0 with Engine 29.4.3, Buildx 0.33.0 and BuildKit 0.29.0 was used on macOS arm64.

| Platform | Target | HTTP SDKs in the image | Packages checked | Image manifest digest |
|---|---|---|---:|---|
| Linux arm64 (native) | `api` | httpx2 2.13.1 | 69 | `sha256:3e161dfc211039a58f32e1fd8501c77fa423a623f874c21ef9f74ee96d22eee6` |
| Linux arm64 (native) | `worker` | httpx 0.28.1, httpx2 2.13.1 | 72 | `sha256:4014e003abc94484f9b0065e06c1ea3b26748020cefc9dae6d0653915164a5fb` |
| Linux amd64 (emulated on arm64) | `api` | httpx2 2.13.1 | 69 | `sha256:3b10cdda6e3f2564b98d18ae8a81aaa9e9aed7523ae141efb1ee890bccf0f7c4` |
| Linux amd64 (emulated on arm64) | `worker` | httpx 0.28.1, httpx2 2.13.1 | 72 | `sha256:4693d0def939d9fe948000809520780095a69edb66c2d6ef9d78275b3810c3df` |

The macOS arm64 dev sync checked 75 packages, including pytest 9.1.1, and passed seven tests. Both SDKs passed the contract smoke on each Linux platform from the worker image. Both platforms rejected each of the three modified attachments before installation.

## Record contract and performance experiments

For a cross-SDK contract comparison, record both SDKs and their transport dependencies. Pin the service revision, target digest, endpoint, Python, input bytes, HTTP version, timeout, retry, proxy and TLS settings. Compare the agreed status, headers and body or error shape for each input. Preserve the raw outputs with the lock hashes and the test command.

For a same-SDK performance comparison, keep the SDK, transport dependencies, interpreter, target architecture, fixture, external binary and actual font identical. Record image digests, host CPU, native or emulated execution, CPU and memory limits, concurrency, connection pool settings, warm-up, repetitions and the one variable under test. Preserve raw timings, error counts and the statistic used to summarize the runs. These smoke runs supply contract and lifecycle evidence.

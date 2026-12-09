#!/usr/bin/env bash
set -euo pipefail

recipe=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
work=$(mktemp -d "${TMPDIR:-/tmp}/fast-ddd-lock.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT

unset UV_PROJECT UV_PROJECT_ENVIRONMENT UV_WORKING_DIR VIRTUAL_ENV
export GIT_CONFIG_GLOBAL=/dev/null UV_PYTHON_DOWNLOADS=never
python_version=3.13.12

uv_project() {
    uv --no-config --no-cache "$@" --python "$python_version"
}

expect_failure() {
    local diagnostic="$1"
    shift
    if "$@" >"$work/expected-failure.log" 2>&1; then
        echo "Expected command to fail: $*" >&2
        exit 1
    fi
    cat "$work/expected-failure.log"
    grep -Fq "$diagnostic" "$work/expected-failure.log"
}

mkdir "$work/service" "$work/wheel"
cp "$recipe/pyproject.toml" "$recipe/uv.lock" "$work/service/"
cd "$work/service"
uv_project lock --check
uv_project sync --frozen --group worker --no-editable
uv --no-config pip check --python .venv/bin/python
cmp "$recipe/uv.lock" uv.lock
"$work/service/.venv/bin/python" -E "$recipe/check_install.py" dev uv.lock

sed 's/"httpx==0.28.1", /"httpx==0.28.1", "httpcore==1.0.7", /' "$recipe/pyproject.toml" > pyproject.toml
expect_failure 'No solution found' uv_project lock --check
grep -Fq 'httpcore==1.0.7 depends on h11>=0.13,<0.15' "$work/expected-failure.log"
grep -Fq 'httpcore2==2.13.1 depends on h11>=0.16' "$work/expected-failure.log"
cmp "$recipe/uv.lock" uv.lock

cd "$work/wheel"
wheel_url=https://files.pythonhosted.org/packages/04/4b/29cac41a4d98d144bf5f6d33995617b185d14b22401f75ca86f384e87ff1/h11-0.16.0-py3-none-any.whl
cat > pyproject.toml <<TOML
[project]
name = "metadata-probe"
version = "0.0.0"
requires-python = "==3.13.*"
dependencies = ["h11 @ $wheel_url"]

[tool.uv]
package = false
TOML
uv_project lock
cp uv.lock "$work/wheel.lock"
expect_failure "requested data wasn't found in the cache" \
    uv_project lock --offline --check --upgrade-package h11
grep -Fq "$wheel_url" "$work/expected-failure.log"
uv_project lock --check --upgrade-package h11
uv_project sync --frozen
.venv/bin/python -E -c 'from importlib.metadata import version; assert version("h11") == "0.16.0"'
cmp "$work/wheel.lock" uv.lock

cd "$recipe"
"$work/service/.venv/bin/python" -E -m pytest -q test_runtime.py

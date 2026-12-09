#!/usr/bin/env bash
set -euo pipefail

platform=${1:?usage: bash smoke.sh linux/arm64 or linux/amd64}
case "$platform" in
    linux/arm64|linux/amd64) arch=${platform#linux/} ;;
    *) echo "Unsupported platform: $platform" >&2; exit 2 ;;
esac

recipe=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
work=$(mktemp -d)
run_id="brownfield-${work##*.}"
run_id=$(printf '%s' "$run_id" | tr '[:upper:]' '[:lower:]')

cleanup() {
    local status=$?
    for role in worker api; do
        if (( status != 0 )); then
            docker logs "$run_id-$role" >&2 2>/dev/null || true
        fi
        docker rm -f "$run_id-$role" >/dev/null 2>&1 || true
    done
    docker image rm "$run_id:api" "$run_id:worker" "$run_id:corrupt" >/dev/null 2>&1 || true
    rm -rf -- "$work"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

build() {
    local role=$1 tag=$2 refresh_stage=$3
    docker buildx build --load --provenance=false --platform "$platform" \
        --progress plain --target "$role" --tag "$run_id:$tag" \
        --no-cache-filter "$refresh_stage" \
        --metadata-file "$work/$tag.json" \
        --build-context "attachments=$work/attachments" "$recipe"
}

wait_for_health() {
    local container=$1 health
    for (( attempt=0; attempt<30; attempt++ )); do
        health=$(docker inspect --format '{{.State.Running}}:{{.State.Health.Status}}' "$container")
        case "$health" in
            true:healthy) return ;;
            true:starting) sleep 1 ;;
            *) break ;;
        esac
    done
    echo "$container did not become healthy: $health" >&2
    return 1
}

startup() {
    local role=$1 uid marker=$2
    shift 2
    docker run --detach --platform "$platform" --name "$run_id-$role" "$@" "$run_id:$role"
    wait_for_health "$run_id-$role"
    uid=$(docker exec "$run_id-$role" awk '/^Uid:/{print $2}' /proc/1/status)
    [[ "$uid" =~ ^[1-9][0-9]*$ ]]
    echo "$platform $role healthy; PID 1 UID=$uid"
    docker exec "$run_id-$role" sh -ec 'test -f /tmp/"brownfield-$1-"*/"$2"' -- "$role" "$marker"
    docker exec -i "$run_id-$role" python -E -c "$(cat "$recipe/check_install.py")" "$role" /dev/stdin < "$recipe/uv.lock"
}

shutdown() {
    local role=$1 container="$run_id-$1"
    docker stop --time 8 "$container" >/dev/null
    [[ "$(docker inspect --format '{{.State.Status}} {{.State.ExitCode}}' "$container")" == 'exited 0' ]]
    mkdir "$work/stopped-$role"
    docker cp "$container:/tmp/." "$work/stopped-$role"
    [[ -z "$(find "$work/stopped-$role" -name "brownfield-$role-*" -print)" ]]
    echo "$platform $role stopped with exit 0; workspace removed"
}

mkdir "$work/attachments"
while read -r digest artifact; do
    [[ "$digest" =~ ^[a-f0-9]{64}$ ]]
    case "$artifact" in
        jq-linux-amd64|jq-linux-arm64)
            url="https://github.com/jqlang/jq/releases/download/jq-1.8.1/$artifact"
            ;;
        fonts-dejavu-core_2.37-8_all.deb)
            url="https://deb.debian.org/debian/pool/main/f/fonts-dejavu/$artifact"
            ;;
        *) echo "Unexpected artifact: $artifact" >&2; exit 1 ;;
    esac
    if [[ -n ${BROWNFIELD_ARTIFACT_DIR:-} ]]; then
        cp "$BROWNFIELD_ARTIFACT_DIR/$artifact" "$work/attachments/$artifact"
    else
        curl --fail --silent --show-error --location --retry 2 --max-time 120 "$url" \
            --output "$work/attachments/$artifact"
    fi
done < "$recipe/external.sha256"

build api api api-build
build worker worker worker-build
for role in api worker; do
    python3 -E - "$platform" "$role" "$work/$role.json" <<'PY'
import json
import sys
from pathlib import Path

platform, role, build_file = sys.argv[1:]
metadata = json.loads(Path(build_file).read_text())
print(
    f"{platform} {role} manifest={metadata['containerimage.digest']} "
    f"config={metadata['containerimage.config.digest']}"
)
PY
done

startup api started --network none
startup worker result.json --network "container:$run_id-api"

docker exec "$run_id-worker" python -E -c '
import httpx
import httpx2

for sdk in (httpx, httpx2):
    response = sdk.get("http://127.0.0.1:8080/health", timeout=5, trust_env=False)
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json"
    assert response.json() == {"status": "ready"}
    print(f"{sdk.__name__} {sdk.__version__}: HTTP {response.status_code} {response.text}")
'
jq_sha=$(awk -v binary="jq-linux-$arch" '$2 == binary {print $1}' "$recipe/external.sha256")
docker logs "$run_id-worker" > "$work/worker-result.json"
python3 -E - "$work/worker-result.json" "$jq_sha" <<'PY'
import json
import sys
from pathlib import Path

result_file, jq_sha = sys.argv[1:]
result = json.loads(Path(result_file).read_text())
assert result == {
    "label": "invoice-01:worker",
    "jqVersion": "jq-1.8.1",
    "jqSha256": jq_sha,
    "fontName": ["DejaVu Sans", "Book"],
    "fontPath": "/usr/local/share/fonts/DejaVuSans.ttf",
    "fontSha256": "57f73e11f51999432bf7ab22ce55b6f945d5eca1bf824404cfa9ec2e3718c84e",
}, result
print(json.dumps(result, sort_keys=True))
PY
shutdown worker
shutdown api

while read -r _ artifact; do
    cp "$work/attachments/$artifact" "$work/original"
    python3 -E - "$work/attachments/$artifact" <<'PY'
import sys
from pathlib import Path

target = Path(sys.argv[1])
original = target.read_bytes()
target.write_bytes(bytes([original[0] ^ 1]) + original[1:])
PY
    if build worker corrupt worker-assets >"$work/corrupt.log" 2>&1; then
        echo "$artifact corruption unexpectedly built" >&2
        exit 1
    fi
    if ! grep -Fq "$artifact: FAILED" "$work/corrupt.log"; then
        cat "$work/corrupt.log" >&2
        exit 1
    fi
    mv "$work/original" "$work/attachments/$artifact"
    echo "$platform rejected $artifact corruption at checksum before installation"
done < "$recipe/external.sha256"

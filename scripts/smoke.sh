#!/usr/bin/env bash
set -euo pipefail

image=${1:-platformforge:stage1}
container=$(docker run --detach --read-only --cap-drop=ALL \
    --security-opt=no-new-privileges --publish 127.0.0.1::8000 "$image")
cleanup() {
    local status=$?
    if (( status != 0 )); then
        docker logs "$container" >&2 || true
    fi
    docker rm -f "$container" >/dev/null
}
trap cleanup EXIT

deadline=$((SECONDS + 45))
while (( SECONDS < deadline )); do
    state=$(docker inspect --format '{{.State.Status}} {{.State.Health.Status}}' "$container")
    case "$state" in
        'running healthy') break ;;
        'running starting') sleep 1 ;;
        *) printf 'Container state: %s\n' "$state" >&2; exit 1 ;;
    esac
done
if [[ "$state" != 'running healthy' ]]; then
    printf 'Container readiness timed out\n' >&2
    exit 1
fi

address=$(docker port "$container" 8000/tcp)
docker exec "$container" python -c 'import os; assert os.getuid() == 10001 and os.getgid() == 10001'
python3 - "$address" <<'PY'
import json
import sys
from urllib.error import HTTPError
from urllib.request import ProxyHandler, build_opener

opener = build_opener(ProxyHandler({}))
base_url = f"http://{sys.argv[1]}"

def get(path, expected_status=200):
    try:
        response = opener.open(base_url + path, timeout=3)
    except HTTPError as error:
        response = error
    with response:
        assert response.status == expected_status, (path, response.status, expected_status)
        return json.load(response)

assert get("/healthz") == {"status": "ok"}
assert get("/readyz") == {"status": "ready"}
assert [item["slug"] for item in get("/api/v1/services")] == ["inventory-api", "platform-catalog"]
assert [item["slug"] for item in get("/api/v1/services?owner=platform&limit=1")] == ["platform-catalog"]
assert [item["slug"] for item in get("/api/v1/services?offset=1")] == ["platform-catalog"]
assert get("/api/v1/services/platform-catalog")["owner"] == "platform"
get("/api/v1/services?limit=0", 422)
get("/api/v1/services?owner=Bad", 422)
get("/api/v1/services/Bad", 422)
get("/api/v1/services/missing", 404)
with opener.open(base_url + "/metrics", timeout=3) as metrics:
    assert metrics.headers.get_content_type() == "text/plain"
    body = metrics.read().decode()
    assert "platformforge_ready 1" in body
    assert 'route="/api/v1/services"' in body
    assert '_duration_seconds_bucket' in body
print("Container smoke checks passed.")
PY

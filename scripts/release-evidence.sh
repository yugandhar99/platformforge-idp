#!/usr/bin/env bash
# Run only on an independent verifier host from a trusted PlatformForge checkout.
set -euo pipefail
umask 077
if (( $# != 4 )); then
    printf 'Usage: %s SERVICE IMAGE_ID SIGNING_KEY NEW_OUTPUT_DIRECTORY\n' "$0" >&2
    exit 2
fi
service=$1 digest=$2 key=$3 output=$4
if [[ ! "$service" =~ ^[a-z0-9]+(-[a-z0-9]+)*$ || ! "$digest" =~ ^sha256:[a-f0-9]{64}$ ]]; then
    printf 'A catalog service and a SHA-256 Docker image ID are required.\n' >&2
    exit 2
fi
[[ "$(docker image inspect --format '{{.Id}}' "$digest")" == "$digest" ]]
mkdir -- "$output"

docker run --rm --pull never --network none --read-only --tmpfs /tmp --cap-drop=ALL \
    --security-opt=no-new-privileges \
    --mount "type=bind,src=$PWD/tests,dst=/tests,readonly" \
    --mount "type=bind,src=$PWD/infra/terraform/examples,dst=/infra/terraform/examples,readonly" \
    --mount "type=bind,src=$PWD/deploy/observability,dst=/deploy/observability,readonly" \
    "$digest" python -m unittest discover -s /tests -v > "$output/runtime-tests.log" 2>&1
scripts/smoke.sh "$digest" > "$output/smoke.log" 2>&1
trivy image --image-src docker --scanners vuln --severity HIGH,CRITICAL \
    --exit-code 1 --timeout 5m "$digest" > "$output/trivy-image.log" 2>&1
python3 - "$service" "$digest" "$output" <<'PY'
import hashlib
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

service, digest, output = sys.argv[1:]
directory = Path(output)
reports = {}
for check in ("runtime-tests", "smoke", "trivy-image"):
    with (directory / (check + ".log")).open("rb") as report:
        reports[check] = "sha256:" + hashlib.file_digest(report, "sha256").hexdigest()
(directory / "evidence.json").write_text(json.dumps({
    "policy": "platformforge-release-v1", "service": service, "digest": digest,
    "verified_at": datetime.now(UTC).isoformat(), "reports": reports,
}, sort_keys=True) + "\n")
PY
openssl dgst -sha256 -sign "$key" -out "$output/evidence.sig" "$output/evidence.json"

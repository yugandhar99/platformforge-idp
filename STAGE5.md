# Stage 5 · Observability and release controls

**Localhost only.** The Grafana 13.3.2 derivative has one **HIGH** finding, CVE-2026-137181, in its linked OpenFGA v1.18.3. Certain evaluation timeouts or cancellations can produce incorrect authorization decisions. OpenFGA v1.23.0 fixes the issue. The final audit did not establish exploitability in this configuration or verify a patched Grafana build. Keep the monitoring stack bound to loopback for trusted local users, with a private admin credential and anonymous access and sign-ups disabled. [Monitoring security record](deploy/observability/SECURITY.md)

## Run the local monitoring stack

From the PlatformForge repository root in WSL Ubuntu, use Docker Compose v2 or later and Python 3.

```bash
python3 scripts/observability-demo.py init
docker compose config -q
docker compose up --detach --build --wait
python3 scripts/observability-demo.py traffic --seconds 150
```

The Compose project is `platformforge-observability`. Its private bridge connects the API, the official Prometheus 3.17.0-rc.0 distroless image and a locally hardened Grafana 13.3.2 build by service name. The published ports bind to 127.0.0.1. Open the API at port 18080, Prometheus at 19090, and Grafana at 13000. The distroless Prometheus runtime uses a new named volume for its non-root UID. The original Prometheus volume is retained. Grafana signs in as `platformforge-admin` using the generated password in `.platformforge/observability/grafana-password`. Read it privately. The directory is accessible to its owner, and Compose mounts the files read-only so each non-root service can read its own input. Grafana keeps its initial password in its local volume. Use Grafana’s password change flow if you need to rotate it.

Grafana provisions the data source and **PlatformForge | Local observability** dashboard on startup. For a manual import, create a Prometheus data source with UID `platformforge-prometheus` and import `deploy/observability/grafana/dashboards/overview.json` under **Dashboards → New → Import**. In Compose, Grafana uses `http://prometheus:9090` and Prometheus scrapes `http://api:8000/metrics` every five seconds.

The demo sends actual catalog requests to the local API and deliberately creates 422 responses with an invalid pagination limit. It uses no bearer credentials. Request counts and logs identify the generator as `traffic=demo` in the Compose profile. The availability graph shows scrape health and API readiness. Request rate uses a one-minute window. HTTP error rate includes 4xx and 5xx responses, and the p95 graph estimates latency from histogram buckets. The last two panels count committed provisioning and GitOps outcomes. Their zero values reflect an empty, ephemeral demo audit store. The catalog traffic performs no lifecycle or GitOps operations.

```bash
curl -fsS http://127.0.0.1:18080/metrics
curl -fsS http://127.0.0.1:19090/api/v1/targets
curl -fsS http://127.0.0.1:13000/api/health
docker compose logs --tail=20 api
docker compose down
```

## Metrics and logs

| Metric | Meaning |
| --- | --- |
| `platformforge_ready` | Application catalog readiness. Prometheus also generates `up` for each scrape target. |
| `platformforge_http_requests_total` | Responses grouped by method, route template, status class and traffic category. |
| `platformforge_http_server_errors_total` | Aggregate count of HTTP 5xx responses. |
| `platformforge_http_request_duration_seconds` | Response-duration histogram by route template. |
| `platformforge_provisioning_outcomes_total` | Committed lifecycle and cluster-verification outcomes by allowlisted outcome. |
| `platformforge_gitops_outcomes_total` | Committed terminal reconciliation outcomes by allowlisted outcome. |

The API exposes unauthenticated aggregate metrics on the trusted local endpoint. It uses an allowlisted method, the registered route template, and a common unmatched-route label. Events include a server-generated correlation ID echoed in `X-Correlation-ID`, status, elapsed time, and a stable error code for unexpected failures. Requests to `/metrics` are excluded from HTTP usage telemetry. Application logs omit raw paths, payloads, authorization headers, tokens and exception text. The Docker entry point disables Uvicorn access logs. Operator failures use stable codes in new audit events.

HTTP counters restart with each worker and the Compose lab uses one worker. Provisioning and GitOps counters are derived from committed SQLite audit rows, so both operator CLIs contribute across processes when pointed at the API’s database. These series are available when the environment API is enabled. For this single-host lab the audit aggregation runs at scrape time, and sustained high-volume usage would require a different aggregation strategy.

## Alert drill and runbooks

Run the live drill after stopping the traffic generator. It stops only this Compose API service, waits for the genuine Prometheus alert to become pending and firing, restarts the API, and checks that the alert clears. Prometheus stays running throughout. Use `docker compose start api` if the drill is interrupted by terminating its host process.

```bash
python3 scripts/observability-drill.py
```

The drill is a deliberate local outage. The offline `promtool` tests use synthetic series and exercise thresholds and recovery without monitoring services. View live alert state at `http://127.0.0.1:19090/alerts`. This stack evaluates rules locally and has no notification receiver.

### PlatformForgeUnavailable

**Critical.** An absent or failing scrape target or a zero readiness gauge for two minutes triggers the alert. Check the Prometheus target error, `docker compose ps`, and the API health and readiness endpoints. Inspect sanitized startup and request logs. Restore the API service, then confirm the scrape is UP and readiness is 1.

### PlatformForgeHTTPFailures

**Warning.** At least three server-side errors in five minutes, sustained for one minute. Use the status and route metrics to locate the failing endpoint, then correlate a reproduced response header with the JSON log event. Inspect local application and database health. Confirm the five-minute error increase falls below threshold after repair.

### PlatformForgeSlowRequests

**Warning.** API p95 response latency above 500 ms for five minutes. Inspect traffic volume and route-level histogram rates. Reproduce a slow request and check for local catalog or database contention. The percentile needs sufficient traffic to be interpretable.

### PlatformForgeOperatorFailures

**Warning.** A committed provisioning failure, cluster verification failure, deletion failure, or failed or blocked reconciliation within ten minutes. Inspect the team-scoped request audit with an authorized principal. Verify the selected cluster UID and ownership or protected drift before an authorized retry. A blocked GitOps preview also triggers the rule because it identifies drift that prevents safe execution.

## Local release decisions

The release CLI uses the existing bearer authorization file and catalog team ownership. A requester submits a digest, a different team `production-approver` explicitly approves or rejects it, and a distinct team operator records a release decision. A reviewer can reject a submitted or approved candidate. Rejection and release are terminal. The append-only SQLite history records timestamp, principal ID, service, digest, action, and, for verified decisions, the evidence and trusted public key fingerprints. Use a private database managed by the trusted host.

The digest is the immutable **local Docker image ID** returned by `docker image inspect`. Docker may return a config or manifest/index digest depending on its image store. The verifier runs the exact ID on its local platform. Approval covers that image and the verified local platform. Registry publishing and attestation for other platforms are outside the workflow’s scope.

An independent trusted verifier holds the signing key and runs the evidence producer against the exact local image ID. The producer signs only after the runtime suite, hardened smoke test and Trivy HIGH/CRITICAL gate succeed. It hashes each captured report into the signed statement. Approval and release each verify the OpenSSL signature against the host-configured key, the exact service and digest, the report hashes, and a seven-day validity window. Release requires the evidence approved earlier. The CLI trusts the verifier and host, including the installed OpenSSL, Docker and Trivy binaries, the verifier checkout, its private key, and its access to current vulnerability data.

On the verifier host, use a private directory and protect the private key from candidates and decision makers.

```bash
umask 077
openssl genpkey -algorithm EC -pkeyopt ec_paramgen_curve:P-256 -out .platformforge/verifier.key
openssl pkey -in .platformforge/verifier.key -pubout -out .platformforge/verifier.pem
digest=$(docker image inspect --format '{{.Id}}' platformforge:stage5-local)
scripts/release-evidence.sh platform-catalog "$digest" .platformforge/verifier.key .platformforge/candidate-evidence
```

Install the public key via a trusted channel and supply the original evidence directory on the decision host. The examples use the distinct Stage 2 demo principal files. The Stage 2 `release.header` file belongs to its production approver and `operator.header` belongs to the operator.

```bash
export PLATFORMFORGE_PRINCIPALS_FILE="$PWD/.platformforge/principals.json"
export PLATFORMFORGE_RELEASE_VERIFIER_KEY="$PWD/.platformforge/verifier.pem"
release=(python -m platformforge.release --db .platformforge/releases.db)
"${release[@]}" --authorization-file .platformforge/requester.header submit platform-catalog "$digest"
"${release[@]}" --authorization-file .platformforge/release.header --evidence .platformforge/candidate-evidence approve platform-catalog "$digest"
"${release[@]}" --authorization-file .platformforge/operator.header --evidence .platformforge/candidate-evidence release platform-catalog "$digest"
"${release[@]}" --authorization-file .platformforge/requester.header audit platform-catalog "$digest"
```

Use the production approver header with the `reject` action to record a rejection. Preserve the signed bundle with the private audit database. Local host administrators control both trust configuration and SQLite integrity. Keep filesystem access restricted and use distinct people and credentials for each role. None of these commands pushes an image, creates a GitHub release, or deploys to Kubernetes.

## Verification commands

```bash
.venv/bin/python -m pip check
.venv/bin/python -m unittest discover -s tests -v
terraform -chdir=infra/terraform fmt -check -recursive
terraform -chdir=infra/terraform init -backend=false -lockfile=readonly -input=false
terraform -chdir=infra/terraform validate -no-color
terraform -chdir=infra/terraform test -no-color
prometheus_image=$(docker compose config --images | awk '/prom\/prometheus/ {print}')
docker run --rm --network none -v "$PWD/deploy/observability:/rules:ro" \
  --entrypoint /bin/promtool "$prometheus_image" check config /rules/prometheus.yml
docker run --rm --network none -v "$PWD/deploy/observability:/rules:ro" \
  --entrypoint /bin/promtool "$prometheus_image" test rules /rules/alerts.test.yml
docker run --rm --network none --read-only --tmpfs /tmp --cap-drop=ALL \
  --security-opt=no-new-privileges \
  --mount "type=bind,src=$PWD/tests,dst=/tests,readonly" \
  --mount "type=bind,src=$PWD/infra/terraform/examples,dst=/infra/terraform/examples,readonly" \
  --mount "type=bind,src=$PWD/deploy/observability,dst=/deploy/observability,readonly" \
  platformforge:stage5-local python -m unittest discover -s /tests -v
scripts/smoke.sh platformforge:stage5-local
trivy fs --scanners vuln --pkg-types library --exit-code 1 --timeout 5m requirements.txt
(
  scan_status=0
  for image in $(docker compose config --images); do
    trivy image --image-src docker --scanners vuln --severity HIGH,CRITICAL --exit-code 1 --timeout 5m "$image" \
      || scan_status=1
  done
  exit "$scan_status"
)
git diff --check
```

The independent CI signature job requires OpenSSL and runs `PYTHONPATH=tests python -m unittest test_release.ReleaseTests -v` with temporary synthetic evidence. The full host suite also exercises the same tests. The runtime image suite skips signature tests when the OpenSSL executable is absent. The other tests, including the dashboard definition checks, use no live cluster or Grafana server. To rerun browser verification in regular WSL Ubuntu, install Playwright separately and run the verification script while demo traffic is active after at least 30 seconds of scrapes.

```bash
python3 -m venv /tmp/platformforge-browser
/tmp/platformforge-browser/bin/python -m pip install playwright==1.56.0
/tmp/platformforge-browser/bin/python -m playwright install --with-deps chromium
/tmp/platformforge-browser/bin/python scripts/verify-observability.py
```

## Recorded results

On December 4, 2026, the local Compose stack ran successfully. Prometheus reported the PlatformForge scrape target UP, and each provisioned Grafana panel rendered live time series. [Dashboard capture](docs/images/observability-dashboard.png)

Retained evidence from the earlier live drill records `pending → firing → resolved` across an API stop and restart. The final audit independently verified the live scrape and all six dashboard panels with demo traffic. It did not repeat the outage drill. The offline rule fixtures passed for all four alerts. The host suite passed 41 Python tests, including seven release tests with real OpenSSL signatures. The Alpine runtime passed 34 tests and skipped the seven signature cases because it lacks the OpenSSL CLI. The Docker smoke test passed, as did Terraform formatting, backend-free initialization, validation and all 12 mock plans. The separate verifier produced signed evidence from the actual app image and the release CLI verifier accepted that evidence. No release decision was recorded for the built image.

Trivy 0.77.0 found zero vulnerabilities in the pinned Python dependencies. The following image counts reflect the security follow-up. [Exact digests, upstream comparison, package changes and residual CVE](deploy/observability/SECURITY.md)

| Image | HIGH | CRITICAL |
| --- | ---: | ---: |
| `platformforge:stage5-local` | 0 | 0 |
| `prom/prometheus:v3.17.0-rc.0-distroless` | 0 | 0 |
| `platformforge-grafana:13.3.2-local` | 1 | 0 |

The Grafana derivative still fails the HIGH/CRITICAL scan threshold for CVE-2026-137181 in the bundled OpenFGA library. Use the monitoring stack only in the isolated local lab. All five hosted jobs passed for audited main commit `be86d11`, covering Python and dependency scanning, OpenSSL signatures, Compose and Prometheus rules, Alpine build/runtime/smoke/scan, and Terraform. The hosted image gate covers the API image. The Grafana and Prometheus scans above were local. [Successful main run](https://github.com/yugandhar99/platformforge-idp/actions/runs/47466805849)

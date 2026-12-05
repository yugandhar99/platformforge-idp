# PlatformForge

Enterprise Self-Service Cloud & DevSecOps Platform

PlatformForge starts with a read-only service catalog for discovering internal services and their owning teams. The Stage 1 catalog is example data committed in `platformforge/services.json`. Changing a record follows normal code review and takes effect on restart. The API is intended for loopback development and isolated testing at this stage. Stage 2 adds an opt-in local workflow for requesting, approving, and provisioning Kubernetes environments.

## Architecture

A client calls the versioned FastAPI API. At startup, Pydantic validates and indexes the bundled catalog by service slug. Reads use that in-memory snapshot. Invalid JSON, malformed records, and duplicate slugs fail startup. Liveness reports that the HTTP process can respond. Readiness requires a loaded catalog and returns HTTP 503 when the snapshot is unavailable. The Docker health check calls readiness.

- `platformforge/catalog.py` defines and loads catalog records.
- `platformforge/main.py` serves the API and manages startup and shutdown.
- `tests/` covers catalog validation and lifecycle behavior.
- `scripts/smoke.sh` runs HTTP checks against a real container under a read-only filesystem, dropped capabilities, and no-new-privileges.

| Endpoint | Behavior |
| --- | --- |
| `GET /healthz` | Process liveness |
| `GET /readyz` | Catalog readiness |
| `GET /api/v1/services` | Slug-sorted list with optional `owner`, `limit` (1–100, default 20), and `offset` (0–1,000,000, default 0) |
| `GET /api/v1/services/{slug}` | Service details, or HTTP 404 for an unknown valid slug |
| `GET /openapi.json` | Machine-readable API contract |

Malformed supported query parameters and slugs return HTTP 422.

## Local development

Use standard CPython 3.14 on glibc Linux (amd64 or arm64), with pip and venv. CI and the container use Python 3.14.10. The runtime lock contains exact direct and transitive versions and wheel hashes.

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip --isolated install --require-hashes --only-binary=:all: -r requirements.txt
python -m pip check
python -m unittest discover -s tests -v
python -m uvicorn platformforge.main:app --host 127.0.0.1 --port 8000 --lifespan on
```

```bash
curl -fsS 'http://127.0.0.1:8000/api/v1/services?owner=platform'
```

## Container and security verification

These commands need a working Docker daemon and access to public package, image, and vulnerability databases. The default Dockerfile uses official Python 3.14.10 on Alpine 3.24, pinned by digest, and installs signed BusyBox and OpenSSL fixes from Alpine's release repositories. It builds the application environment from hash-locked wheels in a separate stage and runs as UID/GID 10001. The smoke script binds a dynamically assigned port to loopback, waits for Docker health, checks real HTTP responses and the runtime UID/GID, and removes the test container on exit.

```bash
scripts/install-trivy.sh artifacts/bin
artifacts/bin/trivy fs --scanners vuln --pkg-types library --skip-dirs .venv --skip-dirs artifacts --exit-code 1 --timeout 5m .
docker build --pull --no-cache --tag platformforge:stage1 .
docker run --rm --mount "type=bind,src=$PWD/tests,dst=/tests,readonly" \
  platformforge:stage1 python -m unittest discover -s /tests -v
scripts/smoke.sh platformforge:stage1
artifacts/bin/trivy image --image-src docker --scanners vuln --severity HIGH,CRITICAL --exit-code 1 --timeout 5m platformforge:stage1
```

The [verification workflow](.github/workflows/verify.yml) uses read-only repository permissions and disables persisted checkout credentials. It checks pull requests, main-branch changes, and the default branch on a weekly schedule to catch newly disclosed vulnerabilities. The Python scan gates all reported severities in the dependency lock. The image scan gates high and critical findings, including unfixed findings. CI verifies a local image with no registry write permission. Release approval is a separate decision tied to the exact scanned image digest.

The [checkout v7.0.1](https://github.com/actions/checkout/releases/tag/v7.0.1) and [setup-python v7.1.0](https://github.com/actions/setup-python/releases/tag/v7.1.0) releases are pinned to GitHub-verified Node.js 24 commits. The [Trivy 0.77.0 installer](https://github.com/aquasecurity/trivy/releases/expanded_assets/v0.77.0) checks the binary archive against its release checksum. The Python base digest comes from the [official image metadata](https://github.com/docker-library/repo-info/blob/master/repos/python/remote/3.14.10-alpine3.24.md).

## Stage 1 status

On December 4, 2026, the Alpine candidate built on Ubuntu, passed the container smoke test, and had **0 HIGH and 0 CRITICAL** findings in the complete application image with Trivy 0.77.0. The original Debian application image had **59 HIGH and 0 CRITICAL** findings. The tested Alpine recipe is now the default. The original recipe is archived in [Dockerfile.debian](Dockerfile.debian).

All five local Python unit tests passed, and the source dependency scan reported zero vulnerabilities. The [Stage 1 verification record](STAGE1.md) lists the scan evidence and the checks still pending for the promoted recipe.

See the [implementation roadmap](ROADMAP.md) for later stages.

## Stage 2 environment provisioning

Development teams can request development, staging, or production environments for catalog services they own. Requests and approvals persist in SQLite. Teams can review an offline infrastructure plan before an authorized operator provisions the namespace, quota, limits, and read-only ServiceAccount permissions. Production provisioning is disabled by default. The API runs without Kubernetes credentials, and the Stage 1 catalog and health checks remain available in catalog-only mode.

See the [Stage 2 guide](STAGE2.md) for the API walkthrough, operator commands, Terraform template, and live integration test.

## Stage 3 identity and GitOps

The environment workflow uses team-scoped bearer principals for requests, approvals, audit access, and operator actions. A local GitOps CLI previews quota drift against a reviewed commit and can reconcile the named quota in an already provisioned namespace with explicit execution and a scoped Kubernetes credential. See the permissions, usage, and live verification checklist in [STAGE3.md](STAGE3.md).

## Stage 4 infrastructure automation

Use the environment operator's `simulate` command to preview a development or staging request without contacting Kubernetes. The JSON is labeled `"mode": "simulation"` and is deterministic for a given request and policy. The Terraform configuration accepts these simulations and the existing API and CLI JSON plan exports. Its reusable module enforces PlatformForge namespace ownership, environment quotas, restricted Pod Security, and read-only namespaced RBAC.

CI checks Terraform formatting, initializes the locked provider without a remote backend, validates the configuration, and runs mock-provider plan tests. See [STAGE4.md](STAGE4.md) for commands, sanitized examples, and the separate provider-backed preview.

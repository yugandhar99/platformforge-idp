# PlatformForge

PlatformForge is a local internal developer platform prototype. It lets teams discover who owns a service, request a Kubernetes environment for that service, and review the proposed resources before a separate operator changes a cluster. The project demonstrates how to connect self-service, least privilege, and infrastructure policy in one auditable workflow.

## Architecture

A loopback FastAPI service loads a version-controlled catalog into memory at startup. The opt-in environment API keeps requests, approvals, and audit events in SQLite. Separate CLIs render plans, provision namespaces, and reconcile reviewed quota intent. The API process needs no Kubernetes credentials. Terraform forms a separate planning path for development and staging.

See [Architecture](ARCHITECTURE.md) for the diagram, data flow, and trust boundaries.

## Features and technical highlights

| Capability | Implementation |
| --- | --- |
| Service discovery | Validated, slug-sorted catalog with owner filtering, pagination, service lookup, and an OpenAPI contract. `/healthz` checks liveness and `/readyz` checks that the catalog is loaded. |
| Environment requests | Catalog ownership determines team scope. Caller-scoped idempotency keys make submissions retryable. SQLite transactions record approvals and lifecycle changes with their application audit events. |
| Namespace lifecycle | An authorized operator applies six resources: Namespace, ResourceQuota, LimitRange, ServiceAccount, Role, and RoleBinding. Context and cluster UID checks, request ownership, and namespace UID checks protect retries and cleanup. |
| Reviewed GitOps | A manual reconciler reads quota intent from the checked-out commit, previews live drift, and can patch a single named quota. UID and resource-version checks reject concurrent changes. |
| Infrastructure policy | Deterministic development and staging simulations render the same six resources offline. A Terraform module validates the exported manifests against policy and supplies its own canonical resources to the Kubernetes provider. |

**Stack** · Python 3.14, FastAPI, Pydantic, Uvicorn, SQLite, Kubernetes, kubectl, Kind, Terraform with the HashiCorp Kubernetes provider, Docker on Alpine, Trivy, and GitHub Actions.

## Quick start

Use CPython 3.14 on glibc Linux (amd64 or arm64). From the repository root, start the catalog with both environment API settings unset. The first install needs access to the package index.

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip --isolated install --require-hashes --only-binary=:all: -r requirements.txt
python -m pip check
python -m uvicorn platformforge.main:app --host 127.0.0.1 --port 8000 --lifespan on
```

In a second terminal:

```bash
curl -fsS http://127.0.0.1:8000/readyz
curl -fsS 'http://127.0.0.1:8000/api/v1/services?owner=platform'
curl -fsS http://127.0.0.1:8000/openapi.json
```

Follow the [demo](DEMO.md) to submit a request, inspect its offline simulation, and see where explicit Kubernetes authorization is required.

## Security

- Environment access uses locally configured bearer identities with SHA-256 token digests, role checks, and team scope. Development and staging require one approver. Production requires two distinct approvers, including a production approver, plus explicit operator opt-in for apply or GitOps execution. Requesters cannot approve their own requests.
- Namespaces use restricted Pod Security labels and resource limits. The generated workload ServiceAccount has token automount disabled and a namespaced Role with read access to Pods and Services.
- Bootstrap and GitOps use separate Kubernetes credentials in the documented workflow. Kubernetes RBAC scopes the reconciler to named resources. The CLI enforces the narrower quota field policy.
- The Alpine runtime uses a digest-pinned Python base, hash-locked wheels, a non-root UID/GID, and a readiness health check. The smoke test runs it with a read-only filesystem, all capabilities dropped, and no new privileges.

## Verification evidence

| Evidence | Recorded result |
| --- | --- |
| Python and container | Stage 4 records 30 Python tests passing in the local venv and runtime image with the Terraform fixtures mounted. The Alpine build and readiness smoke test passed. The local Trivy 0.77.0 scan recorded zero HIGH or CRITICAL image findings for that build. [Stage 4 record](STAGE4.md) |
| Terraform | Stage 4 records successful formatting, backend-free initialization, validation, and 12 mock-provider plan tests. These tests exercise policy without a Kubernetes connection. [Terraform tests](infra/terraform/tests) |
| Live GitOps | The completed Stage 3 test on a disposable Kind cluster checked scoped allow/deny decisions, observed `drift → applied → noop`, verified the pod cap changed from 5 to 4 and checked the audit trail and cleanup. [Live procedure](STAGE3.md#final-live-verification-on-a-disposable-cluster) |
| Hosted CI | The Stage 4 merge commit passed the GitHub Actions verification workflow. It covers source tests and dependency scanning, the Alpine runtime and image scan, and Terraform validation and mock plans. [Successful run](https://github.com/yugandhar99/platformforge-idp/actions/runs/47457606991) |

### Container and security verification

The [verification workflow](.github/workflows/verify.yml) is the reproducible reference for CI commands. It uses read-only repository permissions, disables persisted checkout credentials, and builds and scans a local image. See the [Stage 1 scan record](STAGE1.md) and [Stage 4 reproduction commands](STAGE4.md#verification) for historical results and local checks. Scan results depend on the tested image and vulnerability database.

## Limitations and roadmap

PlatformForge targets a local lab. It uses static identities and single-host SQLite. The audit table is append-only through the application and depends on filesystem integrity. GitOps is invoked manually and does no pruning. Terraform mock results cover policy, while a provider-backed preview requires an authorized cluster for schema discovery and remains unverified. Terraform uses separate state and does not participate in application approvals or audit. Stage 5 monitoring and release controls are deferred.

## Guides

- [Architecture](ARCHITECTURE.md) and [demo walkthrough](DEMO.md)
- [Implementation roadmap](ROADMAP.md) and stage guides for [catalog security](STAGE1.md), [environment provisioning](STAGE2.md), [identity and GitOps](STAGE3.md), and [infrastructure automation](STAGE4.md)
- [Technical presentation outline](PRESENTATION_OUTLINE.md) and [interview guide](INTERVIEW_GUIDE.md)

# PlatformForge — Self-Service Kubernetes Infrastructure & Gi tOps

PlatformForge turns a service catalog entry into an approved, auditable Kubernetes environment request while keeping cluster credentials with the operator.

![Python 3.14](https://img.shields.io/badge/Python-3.14-3776AB?style=flat-square&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-007F73?style=flat-square&logo=fastapi&logoColor=white)
![Kubernetes](https://img.shields.io/badge/Kubernetes-326CE5?style=flat-square&logo=kubernetes&logoColor=white)
![Terraform](https://img.shields.io/badge/Terraform-623CE4?style=flat-square&logo=terraform&logoColor=white)

[Quick start](#quick-start) · [Architecture](#architecture) · [Verification](#verification-evidence) · [Demo walkthrough](DEMO.md)

## The engineering problem

When environment provisioning happens through tickets, chat, and shared cluster credentials, service ownership can become disconnected from the request. Reviewers need to see what they’re approving, operators need to know which cluster and namespace a change targets, and each identity needs only the access its job requires.

## How PlatformForge works

**Discover → Request → Approve → Plan → Provision → Reconcile**

| Step | What happens |
| --- | --- |
| **Discover** | A developer looks up a service and its owning team in the validated catalog. |
| **Request** | A team member requests an environment. SQLite records the owner and deduplicates retries by requester and idempotency key. |
| **Approve** | A separate team approver reviews the request. The API records each approval and its actor. |
| **Plan** | The API or CLI renders a namespace and five namespaced resources from a fixed policy. Reviewers can inspect this offline plan before approval. |
| **Provision** | An operator explicitly applies the approved request to a verified cluster context. The lifecycle CLI records status and audit events. |
| **Reconcile** | An operator previews quota drift against Git intent and can explicitly apply the reviewed change to the provisioned environment. |

## Architecture

```mermaid
flowchart TB
    Team["Requester and approver"]
    Operator["Authorized operator"]

    subgraph Local["Trusted local host"]
        Catalog["Service catalog"]
        API["FastAPI · catalog and request API"]
        DB[("SQLite · requests, approvals, audit")]
        Lifecycle["Environment operator CLI"]
        Reconciler["GitOps reconciler CLI"]
        Intent["Quota intent at local Git HEAD"]
        Plan["Offline manifest plan"]
        TF["Terraform · policy and preview"]

        Catalog --> API
        API <--> DB
        Lifecycle <--> DB
        Reconciler <--> DB
        Intent --> Reconciler
        API --> Plan
        Lifecycle --> Plan
        Plan -->|Exported plan or simulation| TF
    end

    subgraph Lab["Disposable Kind cluster"]
        Kube["Kubernetes API"]
        Resources["Request namespace and managed resources"]
        Kube --> Resources
    end

    subgraph Hosted["GitHub · read-only verification"]
        Repo["PlatformForge repository"]
        CI["Actions · tests, smoke check, scans, mock plans"]
        Repo --> CI
    end

    Team -->|Loopback HTTP| API
    Operator -->|Manual apply or delete| Lifecycle
    Operator -->|Manual preview or execute| Reconciler
    Operator -->|Manual Terraform plan| TF
    Lifecycle -->|Bootstrap context| Kube
    Reconciler -->|Scoped reads and quota patch| Kube
    TF -.->|Schema discovery during provider preview| Kube
```

The API runs without Kubernetes credentials. CI verifies source and build artifacts independently of the cluster. Terraform uses separate local state and namespaces. See the [component and trust boundary details](ARCHITECTURE.md).

## Engineering decisions and safeguards

| Decision | Safeguard |
| --- | --- |
| **Bind requests to team ownership** | Locally configured bearer identities use hashed tokens and team-scoped roles. Self-approval is blocked. Development and staging need one approval. Production needs two distinct approvers, including a production approver, plus explicit operator opt-in for apply or reconciliation writes. |
| **Make the lifecycle safe to retry** | The CLI requires an explicit context, expected cluster UID, and `--execute`. It checks namespace ownership and identity, serializes local writes, and uses a UID precondition on deletion. |
| **Apply a fixed namespace policy** | Restricted Pod Security labels, ResourceQuota, and LimitRange set environment defaults. The workload ServiceAccount disables token automount and has namespace-scoped read access to Pods and Services. |
| **Narrow access after bootstrap** | A separate Kubernetes credential reads named resources and can patch one named ResourceQuota. The CLI checks the full reviewed commit against local HEAD, blocks protected drift, and guards writes with quota UID and resource-version checks. |
| **Check policy offline** | Deterministic development and staging simulations render the same six resources as the lifecycle plan. Terraform validates exports against canonical manifests and tests policy with a mock provider. |
| **Harden the runtime and CI** | The Alpine image uses a digest-pinned Python base, hash-locked wheels, and a non-root user. The smoke test drops capabilities and uses a read-only filesystem. CI has read-only repository permissions and disables persisted checkout credentials. |

## Local observability

A dedicated Compose stack runs the PlatformForge API, Prometheus, and Grafana on loopback. The provisioned dashboard shows request rate, HTTP error rate, p95 latency, readiness, and audited operator outcomes. A local traffic generator and controlled outage exercise the signals. [Stage 5 setup and runbooks](STAGE5.md)

**Localhost only.** The Grafana 13.3.2 derivative has one **HIGH** finding, CVE-2026-137181, in its linked OpenFGA v1.18.3. Certain evaluation timeouts or cancellations can produce incorrect authorization decisions. OpenFGA v1.23.0 fixes the issue. The final audit did not establish exploitability in this configuration or verify a patched Grafana build. Keep the monitoring stack bound to loopback for trusted local users, with a private admin credential and anonymous access and sign-ups disabled. [Monitoring security record](deploy/observability/SECURITY.md)

![Grafana dashboard with live metrics from the local API, showing the deliberate outage and recovery](docs/images/observability-dashboard.png)

*Local lab capture. The short scrape outage and HTTP 422 responses were deliberately generated during verification.*

## Verification evidence

| Check | Recorded result |
| --- | --- |
| **Python and container** | **41 Python tests passed** in the host venv, including seven OpenSSL signature tests. The recorded Alpine run passed 34 and skipped seven because the image lacks the OpenSSL CLI. The hardened readiness smoke test passed. [Stage 5 verification](STAGE5.md#recorded-results) |
| **Local observability** | The audit confirmed the Prometheus scrape and rendered all six Grafana panels with local demo traffic. Retained drill evidence shows the API outage alert went from pending to firing to resolved. All four offline alert fixtures passed. [Stage 5 verification](STAGE5.md#recorded-results) |
| **Terraform policy** | **12 mock-provider plan tests passed**, along with formatting, backend-free initialization, and validation. [Terraform test suite](infra/terraform/tests) |
| **GitHub Actions** | **All five jobs passed** on audited main commit `be86d11` in run 47466805849. The jobs covered Python and the dependency scan, OpenSSL signatures, Compose and Prometheus rules, Alpine build/runtime/smoke/scan, and Terraform. [Successful main run](https://github.com/yugandhar99/platformforge-idp/actions/runs/47466805849) · [Workflow](.github/workflows/verify.yml) |
| **Live Stage 2 lifecycle** | A retained local record corroborates an earlier development provision and cleanup. The final audit did not rerun or independently verify the separate opt-in live integration test. [Stage 2 procedure](STAGE2.md#planning-provisioning-and-cleanup) · [Live walkthrough](DEMO.md#optional-live-kind-walkthrough) |
| **Stage 3 GitOps** | The final audit independently repeated simulated access and reconciliation checks, including `drift → applied → noop`. The earlier Kind walkthrough reported scoped allow/deny checks, a pod cap change from **5 to 4**, audit entries, and cleanup. The audit did not run Kubernetes or independently verify retained live execution output. [Stage 3 evidence and live procedure](STAGE3.md#final-live-verification-on-a-disposable-cluster) |
| **Runtime image scan** | **0 HIGH / 0 CRITICAL** for the API and Prometheus. Grafana failed the threshold with **1 HIGH / 0 CRITICAL** (OpenFGA CVE-2026-137181). Counts apply to the audited Linux amd64 images and December 4, 2026 Trivy database snapshot. Hosted image scanning covers the API. [Monitoring security record](deploy/observability/SECURITY.md) |

### Container and security verification

See the [Stage 1 scan record](STAGE1.md) and [Stage 4 reproduction commands](STAGE4.md#verification) for the image checks and scan scope.

## Quick start

From the repository root on glibc Linux (amd64 or arm64), use CPython 3.14. The initial install needs package index access. The commands start the catalog in loopback-only mode, with no Docker or Kubernetes access needed.

```bash
python3.14 -m venv .venv
. .venv/bin/activate
python -m pip --isolated install --require-hashes --only-binary=:all: -r requirements.txt
env -u PLATFORMFORGE_ENV_DB -u PLATFORMFORGE_PRINCIPALS_FILE \
  python -m uvicorn platformforge.main:app --host 127.0.0.1 --port 8000 --lifespan on
```

In another terminal, check readiness and look up the example service owned by `platform`.

```bash
curl -fsS http://127.0.0.1:8000/readyz
curl -fsS http://127.0.0.1:8000/api/v1/services/platform-catalog
```

Continue with the [demo walkthrough](DEMO.md) to explore requests, offline plans, and reconciliation. See the [architecture guide](ARCHITECTURE.md) for the API, CLI, and Kubernetes permission boundaries.

## Limitations and roadmap

- **Local lab scope.** The environment workflow uses static local identities and single-host SQLite. Audit entries are append-only through the application and depend on host filesystem integrity.
- **On-demand GitOps.** Reconciliation runs once per operator invocation and does no pruning. The CLI verifies commit identity. Review takes place outside the CLI.
- **Terraform preview.** Offline simulation and mock tests are verified. The provider-backed preview still requires cluster schema discovery and remains unverified. Terraform has its own state and sits outside the request approval and audit workflow.
- **Local monitoring and release controls.** The dashboard uses local demo traffic, and the monitoring stack is limited to trusted users on loopback. Release decisions apply to the verified local Docker image digest and platform. Registry enforcement and production deployment are outside the workflow. [Stage 5 scope and verification](STAGE5.md)

## Guides

[Stage 1 · Catalog security](STAGE1.md) · [Stage 2 · Provisioning](STAGE2.md) · [Stage 3 · Identity and GitOps](STAGE3.md) · [Stage 4 · Infrastructure automation](STAGE4.md) · [Stage 5 · Observability and release controls](STAGE5.md)

[Technical presentation outline](PRESENTATION_OUTLINE.md) · [Interview guide](INTERVIEW_GUIDE.md)

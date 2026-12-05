# PlatformForge implementation roadmap

| Stage | Scope | Completion evidence |
| --- | --- | --- |
| 1 · Service catalog | FastAPI read API, validated catalog records, HTTP probes, hardened container, and read-only verification CI | Unit tests, container readiness smoke test, and Python and runtime image scans pass. See the [Stage 1 verification record](STAGE1.md). |
| 2 · Local self-service provisioning | Environment requests, approval policy, persistent audit, offline plans, Kubernetes namespace provisioning and cleanup, and reusable Terraform templates | Request and retry tests, Terraform validation, and an authorized local Kubernetes lifecycle test. See the [Stage 2 guide](STAGE2.md). |
| 3 · Identity and GitOps | Add authenticated operations with app-level RBAC, scoped Kubernetes access, GitOps reconciliation, and audit events | Team-scoped application RBAC, scoped Kubernetes permissions, and reviewed quota reconciliation are implemented with automated allow/deny and drift tests. Live authorization and reconciliation on a disposable cluster remain pending. See [STAGE3.md](STAGE3.md). |
| 4 · Infrastructure automation | Harden the reusable Kubernetes environment module and add backend-free Terraform CI and deterministic development and staging simulations | Python request tests, Terraform validation and mock-provider plan tests, and sanitized examples. See [STAGE4.md](STAGE4.md). |
| 5 · Observability and release controls | Add metrics, structured logs, dashboards, alert testing, and approval for promotion of a scanned image digest | Local failure drill and traceable approval evidence for a candidate digest |

Stages 1 through 4 are in scope. Stage 5 requires separate authorization. Any publishing or release requires explicit project owner approval.

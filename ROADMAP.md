# PlatformForge implementation roadmap

| Stage | Scope | Completion evidence |
| --- | --- | --- |
| 1 · Service catalog | FastAPI read API, validated catalog records, HTTP probes, hardened container, and read-only verification CI | Unit tests, container readiness smoke test, and Python and runtime image scans pass. See the [Stage 1 verification record](STAGE1.md). |
| 2 · Local self-service provisioning | Environment requests, approval policy, persistent audit, offline plans, Kubernetes namespace provisioning and cleanup, and reusable Terraform templates | Request and retry tests, Terraform validation, and an authorized local Kubernetes lifecycle test. See the [Stage 2 guide](STAGE2.md). |
| 3 · Identity and GitOps | Add authenticated operations with app-level RBAC, scoped Kubernetes access, GitOps reconciliation, and audit events | Role allow/deny cases and a reviewed configuration change that reconciles in the local cluster |
| 4 · Infrastructure automation | Add Terraform modules and CI validation. Exercise provisioning requests through plan-only or simulated workflows | Reproducible validation and documented sample plans labeled as simulations |
| 5 · Observability and release controls | Add metrics, structured logs, dashboards, alert testing, and approval for promotion of a scanned image digest | Local failure drill and traceable approval evidence for a candidate digest |

Stages 1 and 2 are in scope. Future stages require separate authorization. Any publishing or release requires explicit project owner approval.

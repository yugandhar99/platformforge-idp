# PlatformForge implementation roadmap

| Stage | Scope | Completion evidence |
| --- | --- | --- |
| 1 · Service catalog | FastAPI read API, validated catalog records, HTTP probes, hardened container, and read-only verification CI | Unit tests, container readiness smoke test, and Python and runtime image scans pass. See the [Stage 1 verification record](STAGE1.md). |
| 2 · Local Kubernetes | Add manifests for an isolated local cluster, with HTTP probes, resource limits, and a restricted pod security context | Reproducible local rollout, probe verification, and namespace cleanup |
| 3 · Identity and GitOps | Add authenticated operations with app-level RBAC, scoped Kubernetes access, GitOps reconciliation, and audit events | Role allow/deny cases and a reviewed configuration change that reconciles in the local cluster |
| 4 · Infrastructure automation | Add Terraform modules and CI validation. Exercise provisioning requests through plan-only or simulated workflows | Reproducible validation and documented sample plans labeled as simulations |
| 5 · Observability and release controls | Add metrics, structured logs, dashboards, alert testing, and approval for promotion of a scanned image digest | Local failure drill and traceable approval evidence for a candidate digest |

Only Stage 1 implementation is in scope. Future stages require separate authorization. Any publishing or release requires explicit project owner approval.

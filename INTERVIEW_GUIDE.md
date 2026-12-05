# PlatformForge interview guide

## Two-minute introduction

I built PlatformForge to explore a common internal platform problem. A developer should be able to find who owns a service, ask for an environment, and see what will be provisioned before anyone touches Kubernetes.

The entry point is a FastAPI service. It validates a version-controlled service catalog at startup and exposes a read API. Teams can opt into an environment workflow. The API uses catalog ownership to scope access, stores requests and approvals in SQLite, and records the actors behind each step. Requesters can preview the manifests before approval. Only a separate operator with the right application role and Kubernetes access can provision the environment.

The part I’d highlight is how I narrowed that Kubernetes access after provisioning. The lifecycle operator needs to create and delete namespaces and their resources. The GitOps reconciler uses a separate credential that can patch one named quota in one namespace. It loads the desired pod cap from the checked-out commit, checks the live resources for protected drift, then uses the quota UID and resource version to guard the write.

The earlier Kind walkthrough reported that a scoped user passed permission checks and changed the development pod cap from five to four. The final audit independently repeated simulated reconciliation, including `drift → applied → noop`. Live Kubernetes authorization, the quota write, and cleanup still lack independently verified execution output. The audit confirmed 41 host Python tests, 12 Terraform mock plans, and five successful CI jobs. Provider-backed Terraform preview remains unverified.

Stage 5 adds structured logs, Prometheus metrics and alert rules, a six-panel Grafana dashboard, and signed evidence for local release decisions. The audit verified all six panels, all four offline alert fixtures, and signed evidence for the local API image. A retained drill records a real API outage and recovery. Grafana retains one HIGH OpenFGA finding, CVE-2026-137181, so the monitoring demo stays on trusted localhost. [Stage 5 results](STAGE5.md#recorded-results)

## Design decisions and challenges

| Decision | Reasoning and challenge |
| --- | --- |
| Keep Kubernetes credentials outside the API | Self-service request and approval can run without cluster connectivity. A separate operator checks approval and targets the selected cluster at execution time. |
| Use SQLite and local file locking | Transactions make request updates and audit events consistent on a single host. File locking coordinates cooperating CLI invocations, and Kubernetes preconditions handle relevant changes outside that lock. |
| Limit GitOps to quota reconciliation | The narrow scope makes permissions and drift behavior inspectable. Kubernetes RBAC limits the named object and the CLI limits managed fields. |
| Validate Terraform inputs against policy-owned manifests | A plan file can be edited. Comparing it to canonical resources prevents extra manifests or widened privileges from becoming provider input. |
| Separate offline and live evidence | Simulated clients and mock providers make policy tests repeatable. Live Kind adds evidence about Kubernetes authorization and patch behavior. Provider-backed planning remains a separate check. |

## Ten interview questions

### 1. What does a green readiness probe establish?

The catalog snapshot is loaded and available. Liveness only reports that the process can respond. Readiness has no dependency on the Kubernetes API and does not establish database or cluster health.

### 2. How do you prevent duplicate requests when a client retries?

SQLite enforces a unique requester and idempotency key pair. The same service and environment return the same request. A different payload with that key returns HTTP 409. A replay also checks the team against the owner saved on the original request.

### 3. How do approval and team permissions work?

The application maps the bearer identity to one configured role and one or more teams. The service owner comes from the catalog on submission and is saved with the request. The requester cannot approve their own request. Production requires two distinct approvers, including a production approver, and the operator must explicitly opt in to apply or execute GitOps for production.

### 4. What happens if provisioning fails after creating the namespace?

The operator records failure and a sanitized reason. An authorized retry rechecks cluster identity, the request ownership annotation, the recorded namespace UID when present, and required Pod Security labels. It then reapplies the namespaced resources to the same owned namespace. Kubernetes UID preconditions protect deletion against targeting a replacement.

### 5. How does the reconciler know which configuration to use?

It reads the tracked regular JSON file at the checked-out commit. Execution requires a supplied full commit ID that matches HEAD. The file is schema-validated, and the target matches the request's service and environment. Review happens outside the CLI.

### 6. How do you prevent a stale quota update?

The reconciler checks namespace identity and protected controls, then issues a JSON Patch with tests for the quota UID and resource version. If another client has changed or replaced the quota since inspection, Kubernetes rejects the patch. A fresh preview reads the current state.

### 7. Can Kubernetes RBAC enforce which quota fields this user changes?

The generated Role limits patch permission to the named ResourceQuota in the request namespace. Field restrictions live in the CLI. It merges only the managed hard quota keys and preserves unrelated keys. A user invoking Kubernetes directly can exercise their full object-level permissions.

### 8. What GitOps evidence would you present?

The earlier Kind walkthrough reported allow/deny checks for the scoped user, a change from five pods to four, `drift → applied → noop`, audit entries, and cleanup. The final audit repeated the simulated checks and did not independently verify live execution output. I would demonstrate the repeatable simulated path and describe the Kind result as historically reported.

### 9. How do simulation, a Terraform mock plan, and a real preview differ?

Simulation renders deterministic manifests from a local request without cluster I/O. Terraform mock plans exercise the module's policy with a mock Kubernetes provider. A real preview uses Kubernetes schema discovery even with refresh disabled, so it needs authorized cluster access. That provider-backed path remains unverified.

### 10. What would you address before relying on this in production?

I would review identity and credential rotation, durable audit storage, and the cluster permission model. I would validate provider-backed planning, verify a Grafana build with the OpenFGA fix, and exercise alert delivery. The current release workflow verifies signed scan evidence for a specific local image ID and separates submission, approval, and release recording. The retained signed bundle establishes verification for the tested image. No release decision was recorded for that image. Registry enforcement and production rollout are outside the prototype.

For demonstration commands and verification references, see the [demo](DEMO.md) and [README evidence table](README.md#verification-evidence).

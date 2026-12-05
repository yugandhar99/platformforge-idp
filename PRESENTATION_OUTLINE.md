# PlatformForge technical presentation

## 1. The platform problem

- Help developers find the owner of an internal service and request a Kubernetes environment with predictable defaults.
- Keep approval and cluster execution attributable to separate identities.

**Speaker notes.** Introduce PlatformForge as a local prototype. Use `platform-catalog` as the running example throughout the presentation.

## 2. Architecture and credential placement

- FastAPI serves discovery and the opt-in environment request workflow.
- SQLite holds request state, approvals, and audit events.
- Separate CLIs hold the operational path to Kubernetes. Terraform has its own planning path.

**Speaker notes.** Show the [architecture diagram](ARCHITECTURE.md#platformforge-architecture). Follow the request from loopback HTTP through the store to the operator. The API process needs no cluster credential.

## 3. From request to approval

- Ownership comes from the catalog and is saved on the request.
- Retries use caller-scoped idempotency keys.
- Development and staging need one approval. Production needs two distinct approvers, one production-qualified, plus an execution opt-in for apply and reconcile.

**Speaker notes.** Explain why approval privileges alone cannot authorize the original requester to approve their own request. Show that changing an idempotent submission's payload causes a conflict.

## 4. Kubernetes lifecycle and safe retries

- Six managed objects establish namespace policy, resource budgets, and read-only workload access.
- Apply checks cluster identity, namespace ownership, UID, and required labels.
- Delete uses a namespace UID precondition and supports asynchronous completion.

**Speaker notes.** Walk through a failure after some objects were applied. A retry reconciles the original owned namespace. Kubernetes finalizers can delay deletion, so the CLI can report `deleting`.

## 5. GitOps with bounded writes

- The checked-out commit provides the desired pod cap.
- The dedicated Kubernetes user can patch only the named quota in the request namespace under the generated bindings.
- Preview checks live drift. Execution matches the supplied full revision and uses quota UID and resource-version tests.

**Speaker notes.** Kubernetes RBAC grants object-level access. The client enforces the field policy and preserves unrelated quota keys. Review happens outside the CLI. Reconciliation is manual.

## 6. Simulation and Terraform policy

- Simulation generates the same six resources from a development or staging request and performs no cluster I/O.
- The Terraform module validates submitted manifests against canonical policy.
- Mock plans test valid inputs and policy violations. A real Terraform preview needs authorized cluster schema discovery.

**Speaker notes.** Compare the 5-pod development and 10-pod staging fixtures. Explain that Terraform has separate state and does not participate in the API approval flow. Provider-backed preview remains unverified.

## 7. Demo and GitOps evidence

- Start with a catalog lookup, show the offline simulation, then run the simulated reconciliation test.
- The earlier Kind walkthrough reported scoped allow/deny checks, a pod cap change from 5 to 4, `drift → applied → noop`, audit entries, and cleanup.
- The final audit independently repeated the simulated checks. It did not perform Kubernetes operations or independently verify retained live execution output.

**Speaker notes.** Use the [demo guide](DEMO.md) for the repeatable path. Any live reenactment requires explicit authorization.

## 8. Local observability and release controls

- Show the six-panel Grafana dashboard with demo API traffic and describe the bounded metrics and structured logs.
- The audit verified the scrape, dashboard, and four offline alert fixtures. The earlier outage drill recorded `pending → firing → resolved`.
- The release workflow verifies signed scan evidence tied to a local Docker image ID and separates submission, approval, and release recording. The audit verified the retained bundle for the API image. No release decision was recorded for that image.
- Grafana failed the local image threshold with one HIGH finding, OpenFGA CVE-2026-137181. Keep monitoring on localhost with trusted users. [Monitoring security record](deploy/observability/SECURITY.md)

**Speaker notes.** Use the [dashboard capture and verification record](STAGE5.md#recorded-results). The demo traffic exercises the API panels. The zero-valued operator panels show that the queries return series.

## 9. Verification and supply chain

- The host suite passed 41 Python tests, including seven OpenSSL signature tests. The recorded Alpine run passed 34 and skipped seven because it lacks the OpenSSL CLI.
- Terraform formatting, backend-free initialization, validation, and all 12 mock plans passed. Provider-backed preview remains unverified.
- All five CI jobs passed for audited main commit `be86d11`. Hosted image scanning covers the API. The local API and Prometheus image scans found zero HIGH or CRITICAL findings. [Verification evidence](README.md#verification-evidence)

## 10. Operating limits

- Single-host SQLite, static local principals, and filesystem-dependent audit integrity.
- Manual GitOps invocation and a separate Terraform path with its own state.
- Trusted loopback monitoring and local release decisions. Alert delivery, registry enforcement, and production rollout are outside the prototype.

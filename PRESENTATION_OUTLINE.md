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

## 7. Demo and live result

- Start with a catalog lookup and show the offline simulation.
- Show the mock reconciliation test.
- Report the completed Kind test separately. The scoped identity passed allow/deny checks, the cap moved from 5 to 4, and the outcomes were `drift → applied → noop`.

**Speaker notes.** Use the [demo guide](DEMO.md). For the recorded Kind result, mention the revision in the audit trail and cleanup of the temporary access and namespace. Any live reenactment requires explicit authorization.

## 8. Verification and supply chain

- 30 Python tests passed locally in the venv and runtime image with fixtures. All 12 Terraform mock-provider plans passed.
- The local Alpine smoke test passed under hardened runtime settings. The recorded Stage 4 image scan found zero HIGH or CRITICAL findings.
- The Stage 4 merge-commit GitHub Actions workflow passed. [Hosted run](https://github.com/yugandhar99/platformforge-idp/actions/runs/47457606991)

**Speaker notes.** Explain the scope of each result. A mock run verifies policy logic. The Kind test validates specific live GitOps behavior. The image finding counts apply to that scanned build and database snapshot. [Stage 4 verification record](STAGE4.md#verification)

## 9. Limits and deferred work

- Single-host SQLite, static local principals, and filesystem-dependent audit integrity.
- Manual GitOps invocation and a separate Terraform preview path.
- Stage 5 monitoring, alert testing, and scanned-image release approval are deferred.

**Speaker notes.** Close by describing which boundaries the prototype demonstrates and which checks a production adoption would require. Keep the results scoped to local verification and hosted CI.

# Stage 3 identity and GitOps

The opt-in environment workflow uses the Stage 2 bearer tokens and principal file. Each configured identity has a unique ID, a unique SHA-256 token digest, one role, and one or more teams. The HTTP API uses the principal configuration loaded at startup. Restart it after changing identities or rotating tokens. The operator CLI loads the same configuration for each invocation. Keep principal IDs stable and assign them to distinct people for production approvals.

## Permissions

| Role | Submit | Read status | Read plan | Read audit | Approve | Apply, delete, and reconcile via CLI |
| --- | --- | --- | --- | --- | --- | --- |
| `requester` | Yes | Yes | Yes | Yes | | |
| `approver` | | Yes | Yes | Yes | Standard approval | |
| `production-approver` | | Yes | Yes | Yes | Production-qualified approval | |
| `operator` | | | Yes | | | Yes |

Every permission is scoped to the principal's configured teams. Submission uses the catalog service owner. Subsequent access uses the owner saved on the request, including idempotency replays. Approvers cannot approve their own requests, even after a role change. Production needs two distinct approving identities, including at least one production approver. Production apply additionally requires `PLATFORMFORGE_ALLOW_PRODUCTION=1`.

Enabled environment endpoints return HTTP 401 for missing or invalid credentials and 403 when the authenticated role lacks permission. For permitted actions, out-of-team requests and services return the same 404 as absent resources. Request bodies and headers cannot grant roles or team membership. Catalog and health endpoints retain their Stage 1 access policy.

## Local operator access

Use the principal setup in [STAGE2.md](STAGE2.md). Assign the `operator` role to its own identity with the appropriate teams. Use the same trusted `PLATFORMFORGE_PRINCIPALS_FILE` as the API. Pass the private file containing the bearer authorization header with `--authorization-file` so the token stays out of command-line arguments.

```bash
python -m platformforge.environment_operator --db .platformforge/requests.db \
  --authorization-file .platformforge/operator.header plan "$request_id"
```

Apply and delete also require `--execute`, `--context`, and `--cluster-uid`. Authorized lifecycle events record the configured principal ID. Existing records retain their recorded actors. Operator authentication is an application check. Protect the local database, principal configuration, header files, and Kubernetes credentials with filesystem permissions. A user with direct write access to the database or control of the CLI's trusted configuration can bypass application checks.

## Reviewed quota reconciliation

`gitops/environments.json` declares desired pod caps for exact catalog service and environment pairs. The schema rejects extra properties, duplicate JSON keys and targets, and caps beyond Stage 2 limits. A target applies to an explicitly selected request that is already provisioned and has a recorded cluster and namespace UID. Run the CLI on the operator host from the Git checkout, with Git and kubectl installed. The CLI reads the regular file from the checked-out Git commit. Execution requires the full reviewed commit ID as `--revision`. Code review is enforced by the repository workflow used by the project owner. The CLI checks the supplied commit ID against HEAD and does not consult a review service. Changes to the working copy, including staged changes, have no effect until included in the selected commit.

Preview reads the explicit context and reports `drift`, `noop`, or `blocked`. With `--execute`, drift in Stage 2 quota fields results in a patch to the named quota, preserving other quota keys. Changes to the namespace ownership, UID, Pod Security labels, quota scopes, or the other managed controls block execution. Missing or foreign resources require separately authorized recovery. The patch checks the quota UID and resource version so a concurrent replacement or change fails safely. Rerun preview after such a conflict. Production execution retains the Stage 2 opt-in. Reconciliation is manual and does no pruning. Stage 2 apply may restore its baseline quota, after which reconciliation can reapply reviewed intent.

Preview and execution record their results in the existing SQLite audit trail, including the operator ID and the loaded revision. A patch attempt records `started` before contacting Kubernetes. Preflight errors after role and team authorization record `failed`. Rejections at the role or team boundary produce no request audit event. A process interruption may leave a `started` entry without a result. The next preview reads the live state. Application audit records depend on the integrity of the local database.

## Scoped Kubernetes access

`access-plan` renders a Role and RoleBinding in the request namespace and a ClusterRole and ClusterRoleBinding granting named namespace GETs only. The reconciler credential can read the five named Stage 2 resources and patch only the `platformforge` quota in that namespace. It needs no namespace create or delete, secret access, impersonation, RBAC writes, or cluster-admin. Use an existing dedicated Kubernetes user and a separate explicit context. A trusted setup administrator must review and install the rendered bindings. Additional groups and bindings on the credential can grant more rights. Kubernetes RBAC scopes the patch to the object, and the CLI enforces the field-level policy. Stage 2 provisioning and cleanup use separate credentials with their existing lifecycle permissions.

## Local verification

From the repository root with the README virtual environment activated, run the full suite or select the environment workflow tests.

```bash
python -m unittest discover -s tests -v
python -m unittest discover -s tests -p 'test_gitops.py' -v
```

The default suite uses temporary SQLite databases and a simulated cluster. Validate the proposed working-copy configuration offline before review.

```bash
python -c 'from pathlib import Path; from platformforge.gitops_config import validate_config; validate_config(Path("gitops/environments.json").read_bytes())'
terraform -chdir=infra/terraform fmt -check -recursive
terraform -chdir=infra/terraform init -backend=false
terraform -chdir=infra/terraform validate
git diff --check
```

### Final live verification on a disposable cluster

The earlier Kind walkthrough reported scoped allow/deny checks, `drift → applied → noop`, a development pod cap change from 5 to 4, audit entries, and cleanup. The final audit repeated the simulated tests, including authorization, protected drift, and patch preconditions. It performed no Kubernetes operations and did not independently verify retained live authorization, quota-write, or cleanup output.

Run these commands only after explicit authorization for the test cluster and after the configuration is included in a reviewed commit. Follow [STAGE2.md](STAGE2.md) to provision a fresh **development** request for `platform-catalog` using the bootstrap context. Keep its `request_id` and `cluster_uid` variables. Set `bootstrap_context` to that same context, `operator_context` to the dedicated scoped user's context for the same cluster, and `operator_user` to the exact authenticated username. Keep the Stage 2 API running for the audit check. The commands assume the private demo paths and loopback API from Stage 2.

```bash
export PLATFORMFORGE_PRINCIPALS_FILE="$PWD/.platformforge/principals.json"
revision=$(git rev-parse --verify HEAD)
gitops=(python -m platformforge.gitops --db .platformforge/requests.db
        --authorization-file .platformforge/operator.header)
"${gitops[@]}" access-plan "$request_id" --user "$operator_user" > .platformforge/gitops-access.json
kubectl --context="$bootstrap_context" apply -f .platformforge/gitops-access.json
namespace="pf-platform-catalog-$request_id"

kubectl --context="$operator_context" auth can-i get namespaces/kube-system
kubectl --context="$operator_context" auth can-i patch resourcequotas/platformforge -n "$namespace"
kubectl --context="$operator_context" auth can-i patch resourcequotas/other -n "$namespace"
kubectl --context="$operator_context" auth can-i patch resourcequotas/platformforge -n default
kubectl --context="$operator_context" auth can-i get secrets -n "$namespace"
kubectl --context="$operator_context" auth can-i delete "namespaces/$namespace"
kubectl --context="$operator_context" auth can-i patch roles/platformforge -n "$namespace"
```

Expect `yes` for the first two authorization checks and `no` for the rest. Kubernetes returns a nonzero exit code for each expected denial. Confirm the rights before reconciling.

```bash
target=(reconcile "$request_id" --context "$operator_context"
        --cluster-uid "$cluster_uid" --revision "$revision")
"${gitops[@]}" "${target[@]}"
"${gitops[@]}" "${target[@]}" --execute
"${gitops[@]}" "${target[@]}" --execute
curl --fail-with-body -sS -H @.platformforge/requester.header \
  "http://127.0.0.1:8000/api/v1/environment-requests/$request_id/audit"
```

Expect `drift`, `applied`, then `noop`. Confirm the audit shows those outcomes and the revision. Remove the temporary permissions with the bootstrap context, then perform the authorized Stage 2 environment cleanup.

```bash
kubectl --context="$bootstrap_context" delete -f .platformforge/gitops-access.json
python -m platformforge.environment_operator --db .platformforge/requests.db \
  --authorization-file .platformforge/operator.header delete "$request_id" \
  --context "$bootstrap_context" --cluster-uid "$cluster_uid" --execute
```

Use this procedure to collect fresh live evidence. The opt-in Stage 2 lifecycle test requires separate authorization to provision and delete resources.

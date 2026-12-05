# Stage 2 environment provisioning

PlatformForge extends the service catalog with team-scoped environment requests. The API writes requests, approvals, and audit events to SQLite. Kubernetes credentials stay with an operator using an existing local context. Rendering a plan requires only the request record and does no infrastructure I/O.

## Run the local API

Use the Python environment from the README. Bind Uvicorn to loopback, use a private directory on the WSL Linux filesystem, and keep the default catalog-only mode when the Stage 2 settings are absent. The following setup creates four local demo identities for the `platform` team. Each authorization file contains a separate random token, and the server configuration contains only its SHA-256 digest. Use separate identities held by distinct people when exercising approval separation beyond a demo.

```bash
umask 077
mkdir -p .platformforge
python - <<'PY'
import hashlib
import json
import secrets
from pathlib import Path

directory = Path(".platformforge")
principals = []
for actor, role in (
    ("requester", "requester"), ("reviewer", "approver"),
    ("release", "production-approver"), ("operator", "operator"),
):
    token = secrets.token_urlsafe(32)
    with (directory / f"{actor}.header").open("x") as header:
        header.write(f"Authorization: Bearer {token}\n")
    principals.append({
        "id": actor,
        "role": role,
        "teams": ["platform"],
        "token_sha256": hashlib.sha256(token.encode()).hexdigest(),
    })
with (directory / "principals.json").open("x") as config:
    json.dump(principals, config, indent=2)
PY
export PLATFORMFORGE_ENV_DB="$PWD/.platformforge/requests.db"
export PLATFORMFORGE_PRINCIPALS_FILE="$PWD/.platformforge/principals.json"
python -m uvicorn platformforge.main:app --host 127.0.0.1 --port 8000 --lifespan on
```

Process the example from another terminal with the virtual environment activated.

```bash
set -euo pipefail
endpoint=http://127.0.0.1:8000/api/v1/environment-requests
request_id=$(curl --fail-with-body -sS -H @.platformforge/requester.header \
  -H 'Content-Type: application/json' -H 'Idempotency-Key: local-dev-1' \
  -d '{"service":"platform-catalog","environment":"development"}' "$endpoint" |
  python -c 'import json, sys; print(json.load(sys.stdin)["id"])')
curl --fail-with-body -sS -H @.platformforge/requester.header "$endpoint/$request_id"
curl --fail-with-body -sS -H @.platformforge/requester.header "$endpoint/$request_id/plan"
curl --fail-with-body -sS -X POST -H @.platformforge/reviewer.header "$endpoint/$request_id/approve"
curl --fail-with-body -sS -H @.platformforge/requester.header "$endpoint/$request_id/audit"
```

Development and staging require one team approver. Production requires at least two distinct approvers, including a production approver. The requester cannot approve their own request. Retrying submission with the same caller, body, and idempotency key returns the original UUID. Reusing the key with a different body returns HTTP 409. Use a new key for a new environment. Approvals are idempotent per actor.

## Planning, provisioning, and cleanup

Export the same `PLATFORMFORGE_PRINCIPALS_FILE` in the operator shell. See [STAGE3.md](STAGE3.md) for roles and permissions. Run the offline CLI plan with the request UUID from the API. The plan includes the namespace, environment-specific ResourceQuota, LimitRange defaults and per-container bounds, and a namespace-scoped service account with token automount disabled. Its Role permits only reading Pods and Services in that namespace. The namespace labels enforce the restricted Pod Security Standard.

```bash
python -m platformforge.environment_operator --db .platformforge/requests.db \
  --authorization-file .platformforge/requester.header plan "$request_id" > .platformforge/plan.json
```

After explicit authorization, an operator can use an existing disposable kind cluster. Set `local_context` to the intended context and verify it before obtaining its `kube-system` namespace UID. The operator needs permission to read and manage namespaces and to create or patch the five namespaced resource types in the plan, including normal Kubernetes RBAC binding checks. Run with a trusted local kubeconfig. The API process needs no kubeconfig or Kubernetes permissions.

```bash
export KUBECONFIG="$PWD/artifacts/platformforge/kubeconfig"
local_context=kind-platformforge-lab
cluster_uid=$(kubectl --context="$local_context" get namespace kube-system -o jsonpath='{.metadata.uid}')
python -m platformforge.environment_operator --db .platformforge/requests.db \
  --authorization-file .platformforge/operator.header apply "$request_id" \
  --context "$local_context" --cluster-uid "$cluster_uid" --execute
```

A successful apply records `provisioned`. On a partial failure the audit log records `failed` and a sanitized reason. Rerun the authorized apply to reconcile the same namespace, or explicitly authorize cleanup. The operator binds the request to the cluster UID, verifies the namespace's ownership annotation and recorded UID, and submits deletion with a Kubernetes UID precondition.

```bash
python -m platformforge.environment_operator --db .platformforge/requests.db \
  --authorization-file .platformforge/operator.header delete "$request_id" \
  --context "$local_context" --cluster-uid "$cluster_uid" --execute
```

Deletion removes the namespace and its contents. If the result is `deleting`, rerun the same command to observe completion. Kubernetes finalizers can delay cleanup. Production apply additionally requires `PLATFORMFORGE_ALLOW_PRODUCTION=1` in the operator process even after approval. Keep it unset during local development.

## Terraform template

The root template under `infra/terraform` accepts an exported development or staging plan and uses the reusable environment module. Run `terraform -chdir=infra/terraform init -backend=false` and `terraform -chdir=infra/terraform validate` to check the configuration without a cluster. The Kubernetes provider needs an existing kind cluster for schema discovery during Terraform plan. The offline PlatformForge planner works without one.

```bash
terraform -chdir=infra/terraform plan \
  -var="plan_file=$PWD/.platformforge/plan.json" -var="kube_context=$local_context" -var="kubeconfig_path=$KUBECONFIG"
```

The Terraform template is a separate local infrastructure path. Keep its state separate from CLI-managed environments and use unique namespaces. Terraform operations do not update the API lifecycle or audit log. Keep local state and generated plans private. Any Terraform apply or destroy requires explicit authorization.

## Verification and limitations

The default Alpine image and existing GitHub Actions security gates also cover the expanded Python test suite. The API and lifecycle tests use temporary SQLite databases and a simulated Kubernetes client. For a live test, use an authorized disposable kind cluster. This test creates a namespace, verifies repeat apply, ResourceQuota, LimitRange, and Role permissions, and checks cleanup.

```bash
python -m unittest discover -s tests -v
PLATFORMFORGE_RUN_LIVE_TEST=1 PLATFORMFORGE_TEST_CONTEXT="$local_context" \
  PLATFORMFORGE_TEST_CLUSTER_UID="$cluster_uid" \
  PYTHONPATH=. python tests/integration/live_kubernetes.py
```

Run the container checks from regular WSL Ubuntu with Docker access.

```bash
docker build --pull --no-cache --tag platformforge:stage2 .
docker run --rm --mount "type=bind,src=$PWD/tests,dst=/tests,readonly" \
  platformforge:stage2 python -m unittest discover -s /tests -v
scripts/smoke.sh platformforge:stage2
trivy image --image-src docker --scanners vuln --severity HIGH,CRITICAL \
  --exit-code 1 --timeout 5m platformforge:stage2
```

During implementation, all 10 Python tests passed using a temporary event-loop polling workaround for the restricted runner. Trivy 0.77.0 reported zero dependency vulnerabilities, no detected secrets, and zero misconfigurations in the Terraform configuration and 18 rendered Kubernetes objects across the three environment profiles. The configuration scan used embedded checks because the checks bundle download failed. Docker access was blocked, Terraform was unavailable, and the mutating live Kubernetes test was skipped.

Stage 2 uses single-host SQLite, static local identities, and an application audit table. Keep the database and its operator lock on a local filesystem. Protect the database and principal configuration with filesystem permissions. The audit table is append-only through the application and remains editable by the database owner. Production use needs independent identity, durable auditing, and a reviewed cluster security model.

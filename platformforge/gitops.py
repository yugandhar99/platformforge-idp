"""Preview and reconcile reviewed quota intent for a provisioned environment."""

import argparse
import json
import os
import re
from pathlib import Path
from uuid import UUID

from .environment_operator import Kubectl, KubernetesError, operator_identity, operator_lock, owned_uid
from .environment_store import RequestError, Store
from .environments import OWNER_ANNOTATION, manifests
from .gitops_config import load_config
from .identity import require_permission, team_access

# Only quota is writable. Changes to the other controls require separate review.
RESOURCES = {
    "quota": ("resourcequotas", "", "spec"),
    "limits": ("limitranges", "", "spec"),
    "account": ("serviceaccounts", "", "automountServiceAccountToken"),
    "role": ("roles", "rbac.authorization.k8s.io", "rules"),
    "binding": ("rolebindings", "rbac.authorization.k8s.io", "roleRef"),
}


def bound_request(store, request_id, actor):
    with store.transaction() as db:
        record = store.get(db, request_id)
        team_access(record, actor)
    if record["status"] != "provisioned" or not record["cluster_uid"] or not record["namespace_uid"]:
        raise RequestError(409, "GitOps requires a provisioned request with recorded cluster and namespace UIDs")
    return record


def access_manifest(record, username):
    """Render bindings for a single namespace and an existing Kubernetes user."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.@-]{0,127}", username):
        raise ValueError("Expected an existing non-system Kubernetes username")
    namespace = record["namespace"]
    name = "gitops-" + record["id"]
    api_group = "rbac.authorization.k8s.io"

    def resource(kind, resource_name, **fields):
        metadata = {"name": resource_name}
        if kind in ("Role", "RoleBinding"):
            metadata["namespace"] = namespace
        return {"apiVersion": api_group + "/v1", "kind": kind, "metadata": metadata, **fields}

    def binding(kind, role, resource_name):
        return resource(kind, resource_name,
                        subjects=[{"apiGroup": api_group, "kind": "User", "name": username}],
                        roleRef={"apiGroup": api_group, "kind": role, "name": resource_name})

    rules = [{
        "apiGroups": [group], "resources": [kind], "resourceNames": ["platformforge"],
        "verbs": ["get", "patch"] if key == "quota" else ["get"],
    } for key, (kind, group, _) in RESOURCES.items()]
    return {"apiVersion": "v1", "kind": "List", "items": [
        resource("ClusterRole", name, rules=[{
            "apiGroups": [""], "resources": ["namespaces"], "resourceNames": ["kube-system", namespace],
            "verbs": ["get"],
        }]),
        binding("ClusterRoleBinding", "ClusterRole", name),
        resource("Role", name, rules=rules),
        binding("RoleBinding", "Role", name),
    ]}


def verify_namespace(client, record, cluster_uid, expected):
    if client.cluster_uid() != cluster_uid:
        raise KubernetesError("Cluster UID does not match the explicitly selected cluster")
    namespace = client.namespace(record["namespace"])
    if namespace is None:
        raise KubernetesError("Provisioned namespace is missing")
    owned_uid(namespace, record)
    metadata = namespace["metadata"]
    if metadata.get("deletionTimestamp"):
        raise KubernetesError("Namespace is terminating")
    required = expected["metadata"]["labels"]
    if any(metadata.get("labels", {}).get(key) != value for key, value in required.items()):
        raise KubernetesError("Namespace Pod Security labels have drifted")


def inspect_resources(client, record, desired):
    drift, blocked = [], []
    quota = None
    for key, (kind, group, field) in RESOURCES.items():
        expected = desired[key]
        qualified_kind = f"{kind}.{group}" if group else kind
        current = client.run("get", qualified_kind, expected["metadata"]["name"], "-n", record["namespace"],
                             "--ignore-not-found", "-o", "json")
        if current is None:
            blocked.append({"resource": key, "reason": "missing"})
            continue
        owner = current.get("metadata", {}).get("annotations", {}).get(OWNER_ANNOTATION)
        if owner != record["id"]:
            blocked.append({"resource": key, "reason": "ownership mismatch"})
            continue
        if key == "quota":
            quota = current
            current_spec = current.get("spec", {})
            if current_spec.get("scopes") or current_spec.get("scopeSelector"):
                blocked.append({"resource": key, "reason": "unexpected quota scope"})
            if any(current_spec.get("hard", {}).get(name) != value
                   for name, value in expected["spec"]["hard"].items()):
                drift.append({"resource": key, "field": "spec.hard"})
        elif current.get(field) != expected[field] or (
            key == "binding" and current.get("subjects") != expected["subjects"]
        ):
            blocked.append({"resource": key, "reason": "protected configuration drift"})
    return drift, blocked, quota


def patch_quota(client, record, quota, desired):
    metadata = quota["metadata"]
    if not metadata.get("uid") or not metadata.get("resourceVersion"):
        raise KubernetesError("Quota lacks an immutable UID or resource version")
    hard = quota.get("spec", {}).get("hard", {}) | desired["spec"]["hard"]
    client.run("patch", "resourcequotas", desired["metadata"]["name"], "-n", record["namespace"],
               "--type=json", "--patch-file=/dev/stdin", "-o", "name", body=[
                   {"op": "test", "path": "/metadata/uid", "value": metadata["uid"]},
                   {"op": "test", "path": "/metadata/resourceVersion", "value": metadata["resourceVersion"]},
                   {"op": "add", "path": "/spec/hard", "value": hard},
               ], json_output=False)


def reconcile(store, client, request_id, actor, cluster_uid, *, expected_revision=None, execute=False,
              allow_production=False):
    require_permission(actor, "reconcile")
    with operator_lock(store):
        record = bound_request(store, request_id, actor)
        return reconcile_bound(store, client, record, actor, cluster_uid, expected_revision, execute, allow_production)


def reconcile_bound(store, client, record, actor, cluster_uid, expected_revision, execute, allow_production):
    revision = None
    mode = "execute" if execute else "preview"

    def audit(outcome, **details):
        with store.transaction(write=True) as db:
            store.event(db, record["id"], actor.id, "gitops_reconciliation",
                        revision=revision, mode=mode, outcome=outcome, **details)

    try:
        if not cluster_uid or record["cluster_uid"] != cluster_uid:
            raise RequestError(409, "Request is bound to a different cluster")
        if execute and expected_revision is None:
            raise RequestError(403, "Execution requires the full reviewed Git revision")
        if execute and record["environment"] == "production" and not allow_production:
            raise RequestError(403, "Production provisioning is disabled")
        revision, config = load_config(expected_revision)
        target = next((item for item in config.targets
                       if (item.service, item.environment) == (record["service"], record["environment"])), None)
        if target is None:
            raise RequestError(404, "No GitOps target for this service and environment")

        desired = manifests(record)
        desired["quota"]["spec"]["hard"]["pods"] = str(target.max_pods)
        verify_namespace(client, record, cluster_uid, desired["namespace"])
        drift, blocked, quota = inspect_resources(client, record, desired)
        outcome = "blocked" if blocked else ("drift" if drift else "noop")
        if execute and outcome == "drift":
            audit("started", drift=drift)
            verify_namespace(client, record, cluster_uid, desired["namespace"])
            patch_quota(client, record, quota, desired["quota"])
            outcome = "applied"
        audit(outcome, drift=drift, blocked=blocked)
    except (KubernetesError, RequestError, ValueError):
        audit("failed", reason="reconciliation_failed")
        raise
    return {"request_id": record["id"], "revision": revision, "mode": mode, "outcome": outcome,
            "drift": drift, "blocked": blocked, "desired_quota": desired["quota"]["spec"]["hard"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--authorization-file", type=Path, required=True)
    commands = parser.add_subparsers(dest="action", required=True)
    sync = commands.add_parser("reconcile")
    sync.add_argument("request_id", type=UUID)
    sync.add_argument("--context", required=True)
    sync.add_argument("--cluster-uid", type=UUID, required=True)
    sync.add_argument("--revision", help="Full reviewed commit ID, required for execution")
    sync.add_argument("--execute", action="store_true")
    policy = commands.add_parser("access-plan")
    policy.add_argument("request_id", type=UUID)
    policy.add_argument("--user", required=True)
    args = parser.parse_args()

    try:
        actor = operator_identity(args.authorization_file)
        require_permission(actor, "reconcile")
        if not args.db.is_file():
            parser.error("The request database must already exist")
        store = Store(args.db)
        request_id = str(args.request_id)
        if args.action == "access-plan":
            result = access_manifest(bound_request(store, request_id, actor), args.user)
        else:
            result = reconcile(store, Kubectl(args.context), request_id, actor, str(args.cluster_uid),
                               expected_revision=args.revision, execute=args.execute,
                               allow_production=os.environ.get("PLATFORMFORGE_ALLOW_PRODUCTION") == "1")
        print(json.dumps(result, indent=2))
        if args.action == "reconcile" and args.execute and result["outcome"] == "blocked":
            raise SystemExit(1)
    except (KubernetesError, RequestError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()

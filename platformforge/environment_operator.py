"""Operator commands for explicitly authorized local Kubernetes changes."""

import argparse
import fcntl
import json
import os
import subprocess
from pathlib import Path
from uuid import UUID

from .environment_store import RequestError, Store
from .environments import OWNER_ANNOTATION, manifests


class KubernetesError(Exception):
    pass


class Kubectl:
    def __init__(self, context: str):
        self.context = context

    def run(self, *args, body=None, json_output=True):
        try:
            result = subprocess.run(
                ["kubectl", f"--context={self.context}", "--request-timeout=10s", *args],
                input=json.dumps(body) if body is not None else "",
                capture_output=True, text=True, timeout=15, check=False,
            )
            if result.returncode:
                raise KubernetesError(f"kubectl {args[0]} failed")
            return json.loads(result.stdout) if json_output and result.stdout.strip() else None
        except (OSError, subprocess.TimeoutExpired, ValueError) as error:
            raise KubernetesError(f"kubectl {args[0]} did not complete successfully") from error

    def namespace(self, name):
        return self.run("get", "namespace", name, "--ignore-not-found", "-o", "json")

    def cluster_uid(self):
        system = self.namespace("kube-system")
        if not system:
            raise KubernetesError("Cannot identify the cluster")
        return system["metadata"]["uid"]

    def create_namespace(self, manifest):
        return self.run("create", "-f", "-", "-o", "json", body=manifest)

    def apply_resources(self, resources):
        self.run("apply", "--server-side", "--field-manager=platformforge-stage2", "-f", "-", "-o", "name",
                 body={"apiVersion": "v1", "kind": "List", "items": list(resources)}, json_output=False)

    def delete_namespace(self, name, uid):
        self.run("delete", f"--raw=/api/v1/namespaces/{name}", "-f", "-", body={
            "apiVersion": "v1", "kind": "DeleteOptions", "preconditions": {"uid": uid},
        })


def owned_uid(resource, record):
    metadata = resource["metadata"]
    uid = metadata["uid"]
    if metadata.get("annotations", {}).get(OWNER_ANNOTATION) != record["id"]:
        raise KubernetesError("Namespace is not owned by this request")
    if record["namespace_uid"] not in (None, uid):
        raise KubernetesError("Namespace UID changed")
    return uid


def operate(store, client, request_id, actor, action, expected_cluster_uid, *, allow_production=False):
    # A process lock serializes operator changes across crashes and concurrent invocations.
    lock_path = store.path.resolve().with_suffix(store.path.suffix + ".operator.lock")
    with lock_path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return _operate(store, client, request_id, actor, action, expected_cluster_uid, allow_production)


def _operate(store, client, request_id, actor, action, expected_cluster_uid, allow_production):
    applying = action == "apply"
    with store.transaction(write=True) as db:
        record = store.get(db, request_id)
        status = record["status"]
        if applying and record["environment"] == "production" and not allow_production:
            raise RequestError(403, "Production provisioning is disabled")
        if not applying and status == "deleted":
            return status
        if applying and status not in {"approved", "provisioning", "provisioned", "failed"}:
            raise RequestError(409, "Request must be approved before provisioning")
        if not applying and status not in {
            "provisioning", "provisioned", "failed", "deleting", "deletion_failed",
        }:
            raise RequestError(409, "Request has no infrastructure to delete")
        if record["cluster_uid"] not in (None, expected_cluster_uid):
            raise RequestError(409, "Request is bound to a different cluster")

    try:
        if client.cluster_uid() != expected_cluster_uid:
            raise KubernetesError("Cluster UID does not match the explicitly selected cluster")
    except KubernetesError as error:
        with store.transaction(write=True) as db:
            store.event(db, request_id, actor, "cluster_verification_failed", reason=str(error))
        raise

    name = record["namespace"]
    with store.transaction(write=True) as db:
        db.execute("UPDATE requests SET cluster_uid = ? WHERE id = ?", (expected_cluster_uid, request_id))
        store.transition(db, request_id, actor, "provisioning" if applying else "deleting")

    try:
        namespace = client.namespace(name)
        if applying:
            plan = manifests(record)
            if namespace is None:
                if record["namespace_uid"] is not None:
                    raise KubernetesError("Previously managed namespace is missing")
                namespace = client.create_namespace(plan["namespace"])
            uid = owned_uid(namespace, record)
            if namespace["metadata"].get("deletionTimestamp"):
                raise KubernetesError("Namespace is terminating")
            expected_labels = plan["namespace"]["metadata"]["labels"]
            actual_labels = namespace["metadata"].get("labels", {})
            if any(actual_labels.get(key) != value for key, value in expected_labels.items()):
                raise KubernetesError("Namespace is missing the required Pod Security labels")
            with store.transaction(write=True) as db:
                db.execute("UPDATE requests SET namespace_uid = ? WHERE id = ?", (uid, request_id))
            client.apply_resources(plan[key] for key in plan if key != "namespace")
            state = "provisioned"
        elif namespace is None:
            state = "deleted"
        else:
            uid = owned_uid(namespace, record)
            with store.transaction(write=True) as db:
                db.execute("UPDATE requests SET namespace_uid = ? WHERE id = ?", (uid, request_id))
            if not namespace["metadata"].get("deletionTimestamp"):
                client.delete_namespace(name, uid)
            state = "deleted" if client.namespace(name) is None else "deleting"
    except KubernetesError as error:
        with store.transaction(write=True) as db:
            store.transition(db, request_id, actor, "failed" if applying else "deletion_failed",
                             reason=str(error))
        raise
    with store.transaction(write=True) as db:
        store.transition(db, request_id, actor, state)
    return state


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("action", choices=("plan", "apply", "delete"))
    parser.add_argument("request_id", type=UUID)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--context")
    parser.add_argument("--cluster-uid", type=UUID)
    args = parser.parse_args()
    if not args.db.is_file():
        parser.error("The request database must already exist")
    store = Store(args.db)
    request_id = str(args.request_id)
    try:
        if args.action == "plan":
            with store.transaction() as db:
                record = store.get(db, request_id)
            print(json.dumps({"environment": record["environment"], "manifests": manifests(record)}, indent=2))
            return
        if not (args.execute and args.context and args.cluster_uid):
            parser.error("Changes require --execute, --context, and --cluster-uid")
        status = operate(
            store, Kubectl(args.context), request_id, f"operator-uid-{os.getuid()}", args.action,
            str(args.cluster_uid), allow_production=os.environ.get("PLATFORMFORGE_ALLOW_PRODUCTION") == "1",
        )
        print(status)
    except (RequestError, KubernetesError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()

"""Operator commands for explicitly authorized local Kubernetes changes."""

import argparse
import fcntl
import json
import os
import sqlite3
import subprocess
from contextlib import contextmanager
from pathlib import Path
from uuid import UUID

from .environment_store import RequestError, Store
from .environments import OWNER_ANNOTATION, manifests, simulate_plan
from .identity import authenticate_token, load_principals, require_permission, team_access


class KubernetesError(Exception):
    pass


class Kubectl:
    def __init__(self, context: str):
        if not context or not context.strip():
            raise ValueError("An explicit Kubernetes context is required")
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
    if action not in ("apply", "delete"):
        raise ValueError("Unknown operator action")
    require_permission(actor, action)
    with operator_lock(store):
        return _operate(store, client, request_id, actor, action, expected_cluster_uid, allow_production)


@contextmanager
def operator_lock(store):
    # Serialize changes from the local operator processes that share this database.
    lock_path = store.path.resolve().with_suffix(store.path.suffix + ".operator.lock")
    with lock_path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _operate(store, client, request_id, actor, action, expected_cluster_uid, allow_production):
    applying = action == "apply"
    with store.transaction(write=True) as db:
        record = store.get(db, request_id)
        team_access(record, actor)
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
    except KubernetesError:
        with store.transaction(write=True) as db:
            store.event(db, request_id, actor.id, "cluster_verification_failed", reason="cluster_verification_failed")
        raise

    name = record["namespace"]
    with store.transaction(write=True) as db:
        db.execute("UPDATE requests SET cluster_uid = ? WHERE id = ?", (expected_cluster_uid, request_id))
        store.transition(db, request_id, actor.id, "provisioning" if applying else "deleting")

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
    except KubernetesError:
        with store.transaction(write=True) as db:
            store.transition(db, request_id, actor.id, "failed" if applying else "deletion_failed",
                             reason="kubernetes_operation_failed")
        raise
    with store.transaction(write=True) as db:
        store.transition(db, request_id, actor.id, state)
    return state


def operator_identity(authorization_file):
    config = os.environ.get("PLATFORMFORGE_PRINCIPALS_FILE")
    if not config:
        raise ValueError("Set PLATFORMFORGE_PRINCIPALS_FILE to the environment principals file")
    principals = load_principals(Path(config))
    try:
        with authorization_file.open("rb") as header:
            raw = header.read(512)
            value = raw.decode("ascii").rstrip("\r\n")
    except (OSError, UnicodeError):
        raise RequestError(401, "Invalid credentials") from None
    name, _, credentials = value.partition(":")
    scheme, _, token = credentials.lstrip(" ").partition(" ")
    if len(raw) < 512 and name.lower() == "authorization" and scheme.lower() == "bearer":
        return authenticate_token(token, principals)
    raise RequestError(401, "Invalid credentials")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--authorization-file", type=Path, required=True,
                        help="File containing an Authorization: Bearer header")
    parser.add_argument("action", choices=("plan", "simulate", "apply", "delete"))
    parser.add_argument("request_id", type=UUID)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--context")
    parser.add_argument("--cluster-uid", type=UUID)
    args = parser.parse_args()
    if args.action == "simulate" and (args.execute or args.context or args.cluster_uid):
        parser.error("Simulation accepts no execution or cluster options")
    store = Store(args.db)
    request_id = str(args.request_id)
    try:
        actor = operator_identity(args.authorization_file)
        require_permission(actor, "plan" if args.action == "simulate" else args.action)
        if not args.db.is_file():
            parser.error("The request database must already exist")
        if args.action in ("plan", "simulate"):
            try:
                with store.transaction() as db:
                    record = store.get(db, request_id)
                    team_access(record, actor)
            except sqlite3.Error:
                parser.exit(1, "Cannot read the environment request database\n")
            if args.action == "simulate":
                print(json.dumps(simulate_plan(record), indent=2, sort_keys=True))
            else:
                print(json.dumps({"environment": record["environment"], "manifests": manifests(record)}, indent=2))
            return
        if not (args.execute and args.context and args.cluster_uid):
            parser.error("Changes require --execute, --context, and --cluster-uid")
        status = operate(
            store, Kubectl(args.context), request_id, actor, args.action,
            str(args.cluster_uid), allow_production=os.environ.get("PLATFORMFORGE_ALLOW_PRODUCTION") == "1",
        )
        print(status)
    except (RequestError, KubernetesError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()

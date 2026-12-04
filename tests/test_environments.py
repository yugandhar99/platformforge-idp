import asyncio
import hashlib
import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from platformforge.environment_operator import KubernetesError, operate
from platformforge.environment_store import RequestError, Store
from platformforge.main import create_app

ROUTE = "/api/v1/environment-requests"


class EnvironmentAPITests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = self.enterContext(TemporaryDirectory())
        path = Path(directory)
        self.tokens = {name: uuid4().hex for name in ("dev", "review", "release", "other")}
        roles = {"dev": "requester", "review": "approver", "release": "production-approver", "other": "requester"}
        principals = [{
            "id": name, "role": roles[name], "teams": ["platform" if name != "other" else "operations"],
            "token_sha256": hashlib.sha256(token.encode()).hexdigest(),
        } for name, token in self.tokens.items()]
        (path / "principals.json").write_text(json.dumps(principals))
        self.enterContext(patch.dict(os.environ, {
            "PLATFORMFORGE_ENV_DB": str(path / "requests.db"),
            "PLATFORMFORGE_PRINCIPALS_FILE": str(path / "principals.json"),
        }))
        self.app = create_app()
        await self.enterAsyncContext(self.app.router.lifespan_context(self.app))

    async def call(self, method, path, *, actor=None, body=None, key=None):
        headers = []
        if actor is not None:
            headers.append((b"authorization", f"Bearer {self.tokens[actor]}".encode()))
        if key is not None:
            headers.append((b"idempotency-key", key.encode()))
        if body is not None:
            headers.append((b"content-type", b"application/json"))
        scope = {
            "type": "http", "asgi": {"spec_version": "2.4"}, "method": method, "path": path, "query_string": b"",
            "headers": headers, "scheme": "http", "server": ("localhost", 80),
        }
        messages = []

        received = False

        async def receive():
            nonlocal received
            if received:
                await asyncio.Future()
            received = True
            return {"type": "http.request", "body": json.dumps(body).encode() if body is not None else b""}

        async def send(message):
            messages.append(message)

        await asyncio.wait_for(self.app(scope, receive, send), timeout=3)
        return messages[0]["status"], json.loads(b"".join(message.get("body", b"") for message in messages[1:]))

    async def test_request_idempotency_validation_and_team_access(self):
        body = {"service": "platform-catalog", "environment": "development"}
        self.assertEqual((await self.call("POST", ROUTE, key="one", body=body))[0], 401)
        self.assertEqual((await self.call("POST", ROUTE, actor="dev", key="one",
                                         body=body | {"environment": "unknown"}))[0], 422)
        status, record = await self.call("POST", ROUTE, actor="dev", key="one", body=body)
        self.assertEqual(status, 201)
        self.assertEqual(record["status"], "pending")
        self.assertEqual((await self.call("POST", ROUTE, actor="dev", key="one", body=body))[1], record)
        self.assertEqual((await self.call("POST", ROUTE, actor="dev", key="one",
                                         body=body | {"environment": "staging"}))[0], 409)
        path = f"{ROUTE}/{record['id']}"
        self.assertEqual((await self.call("GET", path, actor="other"))[0], 404)
        self.assertEqual((await self.call("POST", path + "/approve", actor="dev"))[0], 403)
        self.assertEqual((await self.call("POST", path + "/approve", actor="review"))[1]["status"], "approved")

    async def test_production_approval_plan_and_persistence(self):
        _, record = await self.call("POST", ROUTE, actor="dev", key="prod",
                                    body={"service": "platform-catalog", "environment": "production"})
        path = f"{ROUTE}/{record['id']}"
        for _ in range(2):
            self.assertEqual((await self.call("POST", path + "/approve", actor="review"))[1]["status"], "pending")
        self.assertEqual((await self.call("POST", path + "/approve", actor="release"))[1]["status"], "approved")
        self.app = create_app()
        await self.enterAsyncContext(self.app.router.lifespan_context(self.app))
        self.assertEqual((await self.call("GET", path, actor="dev"))[1]["status"], "approved")
        plan = (await self.call("GET", path + "/plan", actor="dev"))[1]["manifests"]
        self.assertFalse(plan["account"]["automountServiceAccountToken"])
        self.assertEqual(plan["quota"]["spec"]["hard"]["pods"], "20")
        self.assertEqual(plan["role"]["rules"][0]["verbs"], ["get", "list", "watch"])
        self.assertEqual({item["metadata"]["namespace"] for key, item in plan.items() if key != "namespace"},
                         {record["namespace"]})
        events = (await self.call("GET", path + "/audit", actor="dev"))[1]
        self.assertEqual([event["action"] for event in events],
                         ["requested", "approval_recorded", "approval_recorded", "approved"])


class FakeCluster:
    def __init__(self):
        self.current = None
        self.creates = 0
        self.resources = []
        self.fail = False

    def cluster_uid(self):
        return "test-cluster"

    def namespace(self, name):
        return self.current

    def create_namespace(self, manifest):
        self.creates += 1
        self.current = {"metadata": manifest["metadata"] | {"uid": "original-namespace"}}
        return self.current

    def apply_resources(self, resources):
        self.resources = list(resources)
        if self.fail:
            raise KubernetesError("simulated resource failure")

    def delete_namespace(self, name, uid):
        assert uid == self.current["metadata"]["uid"]
        self.current["metadata"]["deletionTimestamp"] = "now"


class OperatorTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.store = Store(Path(directory) / "requests.db")
        self.store.initialize()
        self.cluster = FakeCluster()

    def request(self, environment="development"):
        with self.store.transaction(write=True) as db:
            return self.store.submit(db, service="platform-catalog", owner="platform",
                                     environment=environment, actor="dev", key=environment)

    def approve(self, record, actor="review", production=False):
        with self.store.transaction(write=True) as db:
            return self.store.approve(db, self.store.get(db, record["id"]), actor, production=production)

    def operate(self, record, action="apply", cluster_uid="test-cluster"):
        return operate(self.store, self.cluster, record["id"], "operator", action, cluster_uid)

    def test_production_requires_two_distinct_approvers_and_opt_in(self):
        record = self.request("production")
        with self.assertRaises(RequestError):
            self.approve(record, "dev")
        self.assertEqual(self.approve(record)["status"], "pending")
        self.assertEqual(self.approve(record, "second")["status"], "pending")
        self.assertEqual(self.approve(record, "release", production=True)["status"], "approved")
        with self.assertRaisesRegex(RequestError, "Production provisioning is disabled"):
            self.operate(record)
        self.assertEqual(self.cluster.creates, 0)

    def test_failure_retry_and_asynchronous_delete(self):
        record = self.request()
        with self.assertRaises(RequestError):
            self.operate(record)
        self.approve(record)
        self.cluster.fail = True
        with self.assertRaises(KubernetesError):
            self.operate(record)
        with self.store.transaction() as db:
            self.assertEqual(self.store.get(db, record["id"])["status"], "failed")
        self.cluster.fail = False
        self.assertEqual(self.operate(record), "provisioned")
        self.assertEqual(self.operate(record), "provisioned")
        self.assertEqual(self.cluster.creates, 1)
        self.assertEqual(len(self.cluster.resources), 5)
        self.assertEqual(self.operate(record, "delete"), "deleting")
        self.cluster.current = None
        self.assertEqual(self.operate(record, "delete"), "deleted")
        self.assertEqual(self.operate(record, "delete"), "deleted")

    def test_foreign_namespace_and_cluster_are_refused(self):
        record = self.approve(self.request())
        with self.assertRaisesRegex(KubernetesError, "Cluster UID"):
            self.operate(record, cluster_uid="wrong-cluster")
        self.cluster.current = {"metadata": {"uid": "foreign", "annotations": {}}}
        with self.assertRaisesRegex(KubernetesError, "not owned"):
            self.operate(record)
        with self.assertRaisesRegex(KubernetesError, "not owned"):
            self.operate(record, "delete")
        self.assertNotIn("deletionTimestamp", self.cluster.current["metadata"])

"""Explicitly authorized lifecycle test for a disposable kind cluster."""

import os
import subprocess
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from platformforge.environment_operator import Kubectl, operate
from platformforge.environment_store import Store
from platformforge.identity import Principal


@unittest.skipUnless(os.environ.get("PLATFORMFORGE_RUN_LIVE_TEST") == "1",
                     "Requires explicit authorization to create and delete a test namespace")
class LocalClusterTest(unittest.TestCase):
    def test_provision_retry_rbac_and_delete(self):
        context = os.environ["PLATFORMFORGE_TEST_CONTEXT"]
        expected_uid = os.environ["PLATFORMFORGE_TEST_CLUSTER_UID"]
        self.assertTrue(context.startswith("kind-"), "Use a disposable kind cluster")
        client = Kubectl(context)
        self.assertEqual(client.cluster_uid(), expected_uid)
        directory = self.enterContext(TemporaryDirectory())
        store = Store(Path(directory) / "requests.db")
        store.initialize()
        with store.transaction(write=True) as db:
            record = store.submit(db, service="platform-catalog", owner="platform",
                                  environment="development", actor="integration-requester", key="live")
            record = store.approve(db, record, "integration-approver", production=False)
        request_id = record["id"]
        namespace = record["namespace"]

        actor = Principal(id="integration-operator", role="operator", teams=("platform",), token_sha256="0" * 64)

        def change(action):
            return operate(store, client, request_id, actor, action, expected_uid)

        def cleanup():
            with store.transaction() as db:
                if store.get(db, request_id)["status"] == "approved":
                    return
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline:
                if change("delete") == "deleted":
                    return
                time.sleep(2)
            self.fail(f"Namespace cleanup timed out for {namespace}")

        self.addCleanup(cleanup)
        self.assertEqual(change("apply"), "provisioned")
        uid = client.namespace(namespace)["metadata"]["uid"]
        self.assertEqual(change("apply"), "provisioned")
        self.assertEqual(client.namespace(namespace)["metadata"]["uid"], uid)
        account = client.run("get", "serviceaccount", "platformforge", "-n", namespace, "-o", "json")
        self.assertFalse(account["automountServiceAccountToken"])
        quota = client.run("get", "resourcequota", "platformforge", "-n", namespace, "-o", "json")
        self.assertEqual(quota["spec"]["hard"]["pods"], "5")
        client.run("get", "limitrange", "platformforge", "-n", namespace, "-o", "json")

        for verb, resource, scope, expected in (
            ("list", "pods", namespace, "yes"),
            ("list", "secrets", namespace, "no"),
            ("create", "pods", namespace, "no"),
            ("list", "pods", "default", "no"),
        ):
            with self.subTest(verb=verb, resource=resource, scope=scope):
                result = subprocess.run([
                    "kubectl", f"--context={context}", "--request-timeout=10s", "auth", "can-i", verb,
                    resource, "-n", scope, f"--as=system:serviceaccount:{namespace}:platformforge",
                ], capture_output=True, text=True, timeout=15, check=False)
                self.assertEqual(result.stdout.strip(), expected)


if __name__ == "__main__":
    unittest.main(verbosity=2)

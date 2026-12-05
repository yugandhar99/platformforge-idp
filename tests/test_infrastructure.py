import hashlib
import io
import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from platformforge.environment_operator import main
from platformforge.environment_store import Store
from platformforge.environments import request_namespace, simulate_plan

EXAMPLES = Path(__file__).resolve().parents[1] / "infra/terraform/examples"


class InfrastructurePlanTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory()))
        self.store = Store(self.path / "requests.db")
        self.store.initialize()
        token = uuid4().hex
        self.header = self.path / "requester.header"
        self.header.write_text(f"Authorization: Bearer {token}\n")
        principals = self.path / "principals.json"
        principals.write_text(json.dumps([{
            "id": "dev", "role": "requester", "teams": ["platform"],
            "token_sha256": hashlib.sha256(token.encode()).hexdigest(),
        }]))
        self.enterContext(patch.dict(os.environ, {"PLATFORMFORGE_PRINCIPALS_FILE": str(principals)}))
        self.kubectl = self.enterContext(patch("platformforge.environment_operator.Kubectl"))

    def submit(self, environment, owner="platform"):
        with self.store.transaction(write=True) as db:
            return self.store.submit(db, service="example", owner=owner, environment=environment,
                                     actor="dev", key=f"{owner}:{environment}")

    def invoke(self, request_id, *flags, db=None):
        argv = [
            "environment_operator", "--db", str(db or self.store.path),
            "--authorization-file", str(self.header), "simulate", request_id, *flags,
        ]
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch("sys.argv", argv), patch("sys.stdout", stdout), patch("sys.stderr", stderr):
            try:
                main()
            except SystemExit as error:
                return error.code, stdout.getvalue(), stderr.getvalue()
        return 0, stdout.getvalue(), stderr.getvalue()

    def test_supported_requests_are_deterministic_and_read_only(self):
        for environment, cpu in (("development", "1"), ("staging", "2")):
            with self.subTest(environment=environment):
                record = self.submit(environment)
                result = self.invoke(record["id"])
                self.assertEqual(result, self.invoke(record["id"]))
                code, output, stderr = result
                self.assertEqual((code, stderr), (0, ""))
                plan = json.loads(output)
                self.assertEqual(plan["mode"], "simulation")
                self.assertEqual(plan["environment"], environment)
                self.assertEqual(plan["manifests"]["quota"]["spec"]["hard"]["requests.cpu"], cpu)
                with self.store.transaction() as db:
                    self.assertEqual(self.store.get(db, record["id"]), record)
                    self.assertEqual(db.execute(
                        "SELECT action FROM audit WHERE request_id = ?", (record["id"],)
                    ).fetchone()["action"], "requested")
        self.kubectl.assert_not_called()

    def test_invalid_and_unsafe_inputs(self):
        record = self.submit("development")
        for change in ({"service": "Bad/slug"}, {"environment": "unknown"}, {"namespace": "kube-system"},
                       {"id": "invalid"}, {"id": 123}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                simulate_plan(record | change)
        for request_id, flags, code in (
            ("invalid", (), 2),
            (record["id"], ("--execute",), 2),
            (record["id"], ("--context", "kind-demo"), 2),
            (self.submit("production")["id"], (), 1),
            (self.submit("staging", owner="other")["id"], (), 1),
        ):
            with self.subTest(request_id=request_id, flags=flags):
                actual, output, _ = self.invoke(request_id, *flags)
                self.assertEqual((actual, output), (code, ""))
        self.kubectl.assert_not_called()

    def test_planning_failures_have_no_plan_output(self):
        unknown = "00000000-0000-4000-8000-000000000001"
        self.assertEqual(self.invoke(unknown), (1, "", "Environment request not found\n"))
        broken_db = self.path / "broken.db"
        broken_db.write_text("private test content")
        self.assertEqual(self.invoke(unknown, db=broken_db), (1, "", "Cannot read the environment request database\n"))
        self.kubectl.assert_not_called()

    @unittest.skipUnless(EXAMPLES.is_dir(), "Terraform fixtures are outside the runtime image")
    def test_documentation_examples_match_the_planner(self):
        for environment, suffix in (("development", "1"), ("staging", "2")):
            request_id = f"00000000-0000-4000-8000-00000000000{suffix}"
            plan = simulate_plan({
                "id": request_id, "service": "example", "environment": environment,
                "namespace": request_namespace("example", request_id),
            })
            expected = (EXAMPLES / f"{environment}.simulation.json").read_text()
            self.assertEqual(json.dumps(plan, indent=2, sort_keys=True) + "\n", expected)

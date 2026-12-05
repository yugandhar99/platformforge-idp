import hashlib
import json
import os
import shutil
import subprocess
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from platformforge.catalog import Service
from platformforge.environment_operator import operator_identity
from platformforge.environment_store import RequestError
from platformforge.identity import Principal
from platformforge.release import CHECKS, ReleaseStore, sha256

DIGEST = "sha256:" + "1" * 64
OTHER = "sha256:" + "2" * 64
SERVICE = Service(slug="platform-catalog", name="Catalog", owner="platform",
                  description="Service catalog", lifecycle="active")


@unittest.skipUnless(shutil.which("openssl"), "OpenSSL CLI required for real signature tests")
class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory()))
        self.store = ReleaseStore(self.path / "releases.db")
        self.store.initialize()
        self.sender = self.actor("sender", "requester")
        self.reviewer = self.actor("reviewer", "production-approver")
        self.operator = self.actor("operator", "operator")
        self.key = self.path / "key.pem"
        self.pub = self.path / "pub.pem"
        self.openssl("genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-256", "-out", self.key)
        self.openssl("pkey", "-in", self.key, "-pubout", "-out", self.pub)
        self.statement = {
            "policy": "platformforge-release-v1", "service": SERVICE.slug, "digest": DIGEST,
            "verified_at": datetime.now(UTC).isoformat(), "reports": {},
        }
        for check in CHECKS:
            data = f"synthetic test fixture for {check}\n".encode()
            (self.path / f"{check}.log").write_bytes(data)
            self.statement["reports"][check] = sha256(data)
        self.sign()

    def actor(self, name, role, team="platform"):
        return Principal(id=name, role=role, teams=[team],
                         token_sha256=hashlib.sha256((name * 32).encode()).hexdigest())

    def openssl(self, *args):
        subprocess.run(["openssl", *args], check=True, capture_output=True)

    def sign(self):
        payload = self.path / "evidence.json"
        payload.write_text(json.dumps(self.statement))
        self.openssl("dgst", "-sha256", "-sign", self.key, "-out", self.path / "evidence.sig", payload)

    def decide(self, actor, action, digest=DIGEST, **kwargs):
        return self.store.decide(actor, action, SERVICE, digest,
                                 **({"evidence": self.path, "public_key": self.pub} | kwargs))

    def denied(self, status, *args, **kwargs):
        with self.assertRaises(RequestError) as failure:
            self.decide(*args, **kwargs)
        self.assertEqual(failure.exception.status, status)

    def test_valid_evidence_and_distinct_decision_audit(self):
        self.decide(self.sender, "submit")
        self.decide(self.reviewer, "approve")
        self.decide(self.operator, "release")
        audit = self.decide(self.sender, "audit")
        self.assertEqual([row["action"] for row in audit], ["submit", "approve", "release"])
        self.assertEqual([row["actor"] for row in audit], ["sender", "reviewer", "operator"])
        self.assertEqual(audit[1]["details"], audit[2]["details"])
        self.assertTrue(all(row["digest"] == DIGEST for row in audit))
        self.denied(409, self.operator, "release")

    def test_rejection_is_terminal(self):
        self.decide(self.sender, "submit")
        self.decide(self.reviewer, "approve")
        self.decide(self.reviewer, "reject")
        self.denied(409, self.operator, "release")
        self.assertEqual(self.decide(self.sender, "audit")[-1]["action"], "reject")

    def test_rejects_self_approval_and_self_release_after_role_change(self):
        self.decide(self.sender, "submit")
        self.denied(403, self.actor("sender", "production-approver"), "approve")
        self.decide(self.reviewer, "approve")
        self.denied(403, self.actor("reviewer", "operator"), "release")
        self.denied(403, self.actor("sender", "operator"), "release")

    def test_roles_team_and_digest_format(self):
        self.denied(422, self.sender, "submit", "platformforge:latest")
        self.denied(422, self.sender, "submit", DIGEST + "\n")
        self.decide(self.sender, "submit")
        self.denied(403, self.actor("ordinary-reviewer", "approver"), "approve")
        self.denied(404, self.actor("outsider", "production-approver", "elsewhere"), "approve")
        self.denied(404, self.actor("outsider", "requester", "elsewhere"), "audit")

    def test_requires_signature_exact_digest_complete_and_fresh_reports(self):
        self.decide(self.sender, "submit")
        self.decide(self.sender, "submit", OTHER)
        self.denied(422, self.reviewer, "approve", OTHER)
        self.denied(422, self.reviewer, "approve", evidence=None)
        (self.path / "evidence.json").write_text(json.dumps(self.statement | {"passed": True}))
        self.denied(422, self.reviewer, "approve")
        self.sign()
        (self.path / "smoke.log").write_text("altered")
        self.denied(422, self.reviewer, "approve")
        self.statement["verified_at"] = (datetime.now(UTC) - timedelta(days=8)).isoformat()
        self.statement["reports"]["smoke"] = sha256(b"altered")
        self.sign()
        self.denied(422, self.reviewer, "approve")

    def test_release_rechecks_the_approved_statement(self):
        self.decide(self.sender, "submit")
        self.decide(self.reviewer, "approve")
        self.statement["verified_at"] = datetime.now(UTC).isoformat()
        self.sign()
        self.denied(422, self.operator, "release")

    def test_existing_bearer_authentication(self):
        config = self.path / "principals.json"
        config.write_text(json.dumps([self.sender.model_dump(mode="json")]))
        header = self.path / "header"
        header.write_text("Authorization: Bearer " + "sender" * 32)
        with patch.dict(os.environ, {"PLATFORMFORGE_PRINCIPALS_FILE": str(config)}):
            self.assertEqual(operator_identity(header), self.sender)
            header.write_text("Authorization: Bearer " + "foreign" * 32)
            with self.assertRaises(RequestError):
                operator_identity(header)

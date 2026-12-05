"""Record local release decisions for an immutable image digest."""

import argparse
import hashlib
import json
import os
import re
import sqlite3
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

from .catalog import load_catalog
from .environment_operator import operator_identity
from .environment_store import RequestError, Store
from .identity import require_permission

DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
CHECKS = ("runtime-tests", "smoke", "trivy-image")
PERMISSION = {
    "submit": "release-submit", "approve": "release-review", "reject": "release-review",
    "release": "release-record",
}


def sha256(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def verify_evidence(directory, public_key, service, digest):
    """Verify a detached signature from the independent local verifier and its report bundle."""
    try:
        payload = (directory / "evidence.json").read_bytes()
        signature = directory / "evidence.sig"
        key_bytes = public_key.read_bytes()
        if len(payload) > 8192:
            raise ValueError
        # OpenSSL verifies the actual bytes parsed below. Key location is host configuration.
        result = subprocess.run(
            ["openssl", "dgst", "-sha256", "-verify", str(public_key),
             "-signature", str(signature)],
            input=payload, capture_output=True, timeout=5, check=False,
        )
        if result.returncode or key_bytes != public_key.read_bytes():
            raise ValueError
        statement = json.loads(payload)
        if set(statement) != {"policy", "service", "digest", "verified_at", "reports"}:
            raise ValueError
        if (statement["policy"], statement["service"], statement["digest"]) != (
            "platformforge-release-v1", service, digest,
        ):
            raise ValueError
        timestamp = datetime.fromisoformat(statement["verified_at"])
        now = datetime.now(UTC)
        if not now - timedelta(days=7) <= timestamp <= now:
            raise ValueError
        reports = statement["reports"]
        if set(reports) != set(CHECKS):
            raise ValueError
        for check in CHECKS:
            with (directory / (check + ".log")).open("rb") as report:
                if "sha256:" + hashlib.file_digest(report, "sha256").hexdigest() != reports[check]:
                    raise ValueError
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
        raise RequestError(422, "Release evidence verification failed") from None
    return {"evidence": sha256(payload), "signer": sha256(key_bytes)}


class ReleaseStore(Store):
    def initialize(self):
        with self.transaction(write=True) as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS release_audit (
                    sequence INTEGER PRIMARY KEY,
                    service TEXT NOT NULL,
                    digest TEXT NOT NULL,
                    owner TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    action TEXT NOT NULL,
                    details TEXT NOT NULL
                )
            """)
            db.execute("""
                CREATE INDEX IF NOT EXISTS release_candidate_events
                ON release_audit (service, digest, sequence)
            """)

    def decide(self, actor, action, service, digest, *, evidence=None, public_key=None):
        if not DIGEST.fullmatch(digest):
            raise RequestError(422, "Use a lowercase SHA-256 image digest")
        if action != "audit":
            require_permission(actor, PERMISSION[action])
        if service.owner not in actor.teams:
            raise RequestError(404, "Release candidate not found")
        verified = {}
        if action in {"approve", "release"}:
            if evidence is None or public_key is None:
                raise RequestError(422, "Trusted verifier evidence is required")
            verified = verify_evidence(evidence, public_key, service.slug, digest)

        with self.transaction(write=action != "audit") as db:
            history = [dict(row) for row in db.execute("""
                SELECT * FROM release_audit WHERE service = ? AND digest = ? ORDER BY sequence
            """, (service.slug, digest))]
            if history and history[0]["owner"] != service.owner:
                raise RequestError(404, "Release candidate not found")
            if action == "audit":
                if not history:
                    raise RequestError(404, "Release candidate not found")
                return [row | {"details": json.loads(row["details"])} for row in history]

            previous = history[-1]["action"] if history else None
            allowed = {
                "submit": {None}, "approve": {"submit"}, "reject": {"submit", "approve"},
                "release": {"approve"},
            }
            if previous not in allowed[action]:
                raise RequestError(409, "Decision is invalid for the current candidate state")
            if action != "submit" and actor.id == history[0]["actor"]:
                raise RequestError(403, "Candidate submitter cannot make release decisions")
            if action == "release":
                if actor.id == history[-1]["actor"]:
                    raise RequestError(403, "Release recorder must differ from approver")
                if verified != json.loads(history[-1]["details"]):
                    raise RequestError(422, "Release requires the approved evidence and signer")

            db.execute("""
                INSERT INTO release_audit (service, digest, owner, timestamp, actor, action, details)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (service.slug, digest, service.owner, datetime.now(UTC).isoformat(),
                  actor.id, action, json.dumps(verified)))
        return {"service": service.slug, "digest": digest, "decision": action}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--authorization-file", type=Path, required=True)
    parser.add_argument("--evidence", type=Path)
    parser.add_argument("action", choices=(*PERMISSION, "audit"))
    parser.add_argument("service")
    parser.add_argument("digest")
    args = parser.parse_args()
    try:
        actor = operator_identity(args.authorization_file)
        if args.action != "audit":
            require_permission(actor, PERMISSION[args.action])
        service = load_catalog(Path(__file__).with_name("services.json")).get(args.service)
        if service is None or service.owner not in actor.teams:
            raise RequestError(404, "Release candidate not found")
        key = os.environ.get("PLATFORMFORGE_RELEASE_VERIFIER_KEY")
        store = ReleaseStore(args.db)
        if args.action == "submit":
            store.initialize()
        result = store.decide(actor, args.action, service, args.digest,
                              evidence=args.evidence, public_key=Path(key) if key else None)
    except RequestError as error:
        parser.exit(1, f"{error}\n")
    except (ValueError, sqlite3.Error, OSError):
        parser.exit(1, "Release configuration or audit database unavailable\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()

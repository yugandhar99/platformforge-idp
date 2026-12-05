"""SQLite request state and append-only application audit events."""

import json
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from .environments import request_namespace


class RequestError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class Store:
    def __init__(self, path: Path):
        self.path = path

    @contextmanager
    def transaction(self, *, write: bool = False):
        if write:
            connection = sqlite3.connect(self.path, timeout=15)
        else:
            connection = sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True, timeout=15)
        connection.row_factory = sqlite3.Row
        try:
            with connection:
                connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield connection
        finally:
            connection.close()

    def initialize(self):
        with self.transaction(write=True) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS requests (
                    id TEXT PRIMARY KEY,
                    namespace TEXT NOT NULL UNIQUE,
                    service TEXT NOT NULL,
                    owner TEXT NOT NULL,
                    environment TEXT NOT NULL,
                    requester TEXT NOT NULL,
                    request_key TEXT NOT NULL,
                    status TEXT NOT NULL,
                    cluster_uid TEXT,
                    namespace_uid TEXT,
                    UNIQUE (requester, request_key)
                );
                CREATE TABLE IF NOT EXISTS approvals (
                    request_id TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    production INTEGER NOT NULL,
                    PRIMARY KEY (request_id, actor)
                );
                CREATE TABLE IF NOT EXISTS audit (
                    sequence INTEGER PRIMARY KEY,
                    request_id TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    action TEXT NOT NULL,
                    details TEXT NOT NULL
                );
            """)

    @staticmethod
    def event(db, request_id, actor, action, **details):
        db.execute(
            "INSERT INTO audit (request_id, timestamp, actor, action, details) VALUES (?, ?, ?, ?, ?)",
            (request_id, datetime.now(UTC).isoformat(), actor, action, json.dumps(details)),
        )

    @staticmethod
    def get(db, request_id):
        row = db.execute("SELECT * FROM requests WHERE id = ?", (request_id,)).fetchone()
        if row is None:
            raise RequestError(404, "Environment request not found")
        return dict(row)

    @staticmethod
    def public(db, record):
        response = {key: record[key] for key in (
            "id", "namespace", "service", "owner", "environment", "requester", "status",
        )}
        response["approvals"] = [dict(row) for row in db.execute(
            "SELECT actor, production FROM approvals WHERE request_id = ? ORDER BY actor", (record["id"],)
        )]
        return response

    def submit(self, db, *, service, owner, environment, actor, key, teams=None):
        existing = db.execute(
            "SELECT * FROM requests WHERE requester = ? AND request_key = ?", (actor, key),
        ).fetchone()
        if existing is not None:
            if teams is not None and existing["owner"] not in teams:
                raise RequestError(404, "Environment request not found")
            if (existing["service"], existing["environment"]) != (service, environment):
                raise RequestError(409, "Idempotency key already used for a different request")
            return dict(existing)
        request_id = str(uuid4())
        namespace = request_namespace(service, request_id)
        db.execute(
            "INSERT INTO requests (id, namespace, service, owner, environment, requester, request_key, status) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 'pending')",
            (request_id, namespace, service, owner, environment, actor, key),
        )
        self.event(db, request_id, actor, "requested", environment=environment)
        return self.get(db, request_id)

    def approve(self, db, record, actor, *, production):
        request_id = record["id"]
        if record["requester"] == actor:
            raise RequestError(403, "Requesters cannot approve their own requests")
        if db.execute(
            "SELECT 1 FROM approvals WHERE request_id = ? AND actor = ?", (request_id, actor),
        ).fetchone():
            return record
        if record["status"] != "pending":
            raise RequestError(409, "Request is no longer pending approval")
        db.execute("INSERT INTO approvals VALUES (?, ?, ?)", (request_id, actor, production))
        self.event(db, request_id, actor, "approval_recorded", production=production)
        count, production_count = db.execute(
            "SELECT COUNT(*), SUM(production) FROM approvals WHERE request_id = ?", (request_id,)
        ).fetchone()
        if record["environment"] != "production" or (count >= 2 and production_count >= 1):
            return self.transition(db, request_id, actor, "approved")
        return record

    def transition(self, db, request_id, actor, state, **details):
        db.execute("UPDATE requests SET status = ? WHERE id = ?", (state, request_id))
        self.event(db, request_id, actor, state, **details)
        return self.get(db, request_id)

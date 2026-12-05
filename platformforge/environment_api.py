"""Opt-in local API. Authentication uses preconfigured SHA-256 token digests."""

import hashlib
import hmac
import json
import os
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, StringConstraints, TypeAdapter, model_validator

from .catalog import Slug
from .environment_store import RequestError, Store
from .environments import EnvironmentRequest, manifests

router = APIRouter(prefix="/api/v1/environment-requests")
bearer = HTTPBearer(auto_error=False)


class Principal(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    id: Slug
    token_sha256: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
    role: Literal["requester", "approver", "production-approver"]
    teams: list[Slug]

    @model_validator(mode="after")
    def require_teams(self):
        if not self.teams:
            raise ValueError("At least one team is required")
        return self


def initialize(app):
    app.state.environment_store = None
    database = os.environ.get("PLATFORMFORGE_ENV_DB")
    principals_file = os.environ.get("PLATFORMFORGE_PRINCIPALS_FILE")
    if database is None and principals_file is None:
        return
    if not database or not principals_file:
        raise ValueError("Environment API requires both database and principals file paths")
    try:
        principals = TypeAdapter(list[Principal]).validate_json(Path(principals_file).read_bytes())
    except ValueError:
        raise ValueError("Invalid environment principal configuration") from None
    if not principals or any(
        len({getattr(principal, key) for principal in principals}) != len(principals)
        for key in ("id", "token_sha256")
    ):
        raise ValueError("Environment principals require unique IDs and token digests")
    store = Store(Path(database))
    store.initialize()
    app.state.environment_principals = principals
    app.state.environment_store = store


def authenticate(request: Request, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]):
    if getattr(request.app.state, "environment_store", None) is None:
        raise HTTPException(404, "Environment API disabled")
    if credentials and 32 <= len(credentials.credentials) <= 256:
        digest = hashlib.sha256(credentials.credentials.encode()).hexdigest()
        for principal in request.app.state.environment_principals:
            if hmac.compare_digest(principal.token_sha256, digest):
                return principal
    raise HTTPException(401, "Invalid credentials", headers={"WWW-Authenticate": "Bearer"})


Actor = Annotated[Principal, Depends(authenticate)]


def team_access(record, actor):
    if record["owner"] not in actor.teams:
        raise RequestError(404, "Environment request not found")


@router.post("", status_code=201)
def submit(
    request: Request, body: EnvironmentRequest, actor: Actor,
    key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128,
                               pattern=r"^[a-zA-Z0-9_.-]+$")],
):
    if actor.role != "requester":
        raise RequestError(403, "Requester role required")
    service = request.app.state.catalog.get(body.service)
    if service is None or service.owner not in actor.teams:
        raise RequestError(404, "Service not found")
    store = request.app.state.environment_store
    with store.transaction(write=True) as db:
        record = store.submit(db, service=body.service, owner=service.owner,
                              environment=body.environment, actor=actor.id, key=key)
        return store.public(db, record)


@router.get("/{request_id}")
def status(request: Request, request_id: UUID, actor: Actor):
    store = request.app.state.environment_store
    with store.transaction() as db:
        record = store.get(db, str(request_id))
        team_access(record, actor)
        return store.public(db, record)


@router.post("/{request_id}/approve")
def approve(request: Request, request_id: UUID, actor: Actor):
    if actor.role not in ("approver", "production-approver"):
        raise RequestError(403, "Approver role required")
    store = request.app.state.environment_store
    with store.transaction(write=True) as db:
        record = store.get(db, str(request_id))
        team_access(record, actor)
        record = store.approve(db, record, actor.id, production=actor.role == "production-approver")
        return store.public(db, record)


@router.get("/{request_id}/plan")
def plan(request: Request, request_id: UUID, actor: Actor):
    store = request.app.state.environment_store
    with store.transaction() as db:
        record = store.get(db, str(request_id))
        team_access(record, actor)
        return {"request_id": record["id"], "environment": record["environment"], "manifests": manifests(record)}


@router.get("/{request_id}/audit")
def audit(request: Request, request_id: UUID, actor: Actor):
    store = request.app.state.environment_store
    with store.transaction() as db:
        record = store.get(db, str(request_id))
        team_access(record, actor)
        events = db.execute(
            "SELECT sequence, timestamp, actor, action, details FROM audit WHERE request_id = ? ORDER BY sequence",
            (record["id"],),
        )
        return [dict(event) | {"details": json.loads(event["details"])} for event in events]

"""Opt-in local API. Authentication uses preconfigured SHA-256 token digests."""

import json
import os
from pathlib import Path
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .environment_store import RequestError, Store
from .environments import EnvironmentRequest, manifests
from .identity import PERMISSIONS, Principal, authenticate_token, load_principals, require_permission, team_access

router = APIRouter(prefix="/api/v1/environment-requests")
bearer = HTTPBearer(auto_error=False)


def initialize(app):
    app.state.environment_store = None
    database = os.environ.get("PLATFORMFORGE_ENV_DB")
    principals_file = os.environ.get("PLATFORMFORGE_PRINCIPALS_FILE")
    if database is None and principals_file is None:
        return
    if not database or not principals_file:
        raise ValueError("Environment API requires both database and principals file paths")
    principals = load_principals(Path(principals_file))
    store = Store(Path(database))
    store.initialize()
    app.state.environment_principals = principals
    app.state.environment_store = store


def authenticate(request: Request, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]):
    if getattr(request.app.state, "environment_store", None) is None:
        raise HTTPException(404, "Environment API disabled")
    if credentials and len(request.headers.getlist("authorization")) == 1:
        try:
            return authenticate_token(credentials.credentials, request.app.state.environment_principals)
        except RequestError as error:
            raise HTTPException(401, str(error), headers={"WWW-Authenticate": "Bearer"}) from None
    raise HTTPException(401, "Invalid credentials", headers={"WWW-Authenticate": "Bearer"})


Actor = Annotated[Principal, Depends(authenticate)]


@router.post("", status_code=201)
def submit(
    request: Request, body: EnvironmentRequest, actor: Actor,
    key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128,
                               pattern=r"^[a-zA-Z0-9_.-]+$")],
):
    require_permission(actor, "submit")
    service = request.app.state.catalog.get(body.service)
    if service is None or service.owner not in actor.teams:
        raise RequestError(404, "Service not found")
    store = request.app.state.environment_store
    with store.transaction(write=True) as db:
        record = store.submit(db, service=body.service, owner=service.owner,
                              environment=body.environment, actor=actor.id, key=key, teams=actor.teams)
        return store.public(db, record)


@router.get("/{request_id}")
def status(request: Request, request_id: UUID, actor: Actor):
    require_permission(actor, "status")
    store = request.app.state.environment_store
    with store.transaction() as db:
        record = store.get(db, str(request_id))
        team_access(record, actor)
        return store.public(db, record)


@router.post("/{request_id}/approve")
def approve(request: Request, request_id: UUID, actor: Actor):
    require_permission(actor, "approve")
    store = request.app.state.environment_store
    with store.transaction(write=True) as db:
        record = store.get(db, str(request_id))
        team_access(record, actor)
        record = store.approve(db, record, actor.id, production="production-approval" in PERMISSIONS[actor.role])
        return store.public(db, record)


@router.get("/{request_id}/plan")
def plan(request: Request, request_id: UUID, actor: Actor):
    require_permission(actor, "plan")
    store = request.app.state.environment_store
    with store.transaction() as db:
        record = store.get(db, str(request_id))
        team_access(record, actor)
        return {"request_id": record["id"], "environment": record["environment"], "manifests": manifests(record)}


@router.get("/{request_id}/audit")
def audit(request: Request, request_id: UUID, actor: Actor):
    require_permission(actor, "audit")
    store = request.app.state.environment_store
    with store.transaction() as db:
        record = store.get(db, str(request_id))
        team_access(record, actor)
        events = db.execute(
            "SELECT sequence, timestamp, actor, action, details FROM audit WHERE request_id = ? ORDER BY sequence",
            (record["id"],),
        )
        return [dict(event) | {"details": json.loads(event["details"])} for event in events]

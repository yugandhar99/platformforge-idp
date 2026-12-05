"""Shared bearer identities and team-scoped environment permissions."""

import hashlib
import hmac
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints, TypeAdapter, model_validator

from .catalog import Slug
from .environment_store import RequestError

Role = Literal["requester", "approver", "production-approver", "operator"]
Permission = Literal[
    "submit", "approve", "production-approval", "status", "plan", "audit", "apply", "delete", "reconcile",
    "release-submit", "release-review", "release-record",
]
REVIEW_PERMISSIONS = frozenset({"approve", "status", "plan", "audit"})
PERMISSIONS = {
    "requester": frozenset({"submit", "status", "plan", "audit", "release-submit"}),
    "approver": REVIEW_PERMISSIONS,
    "production-approver": REVIEW_PERMISSIONS | {"production-approval", "release-review"},
    "operator": frozenset({"plan", "apply", "delete", "reconcile", "release-record"}),
}


class Principal(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    id: Slug
    token_sha256: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
    role: Role
    teams: tuple[Slug, ...]

    @model_validator(mode="after")
    def require_teams(self):
        if not self.teams:
            raise ValueError("At least one team is required")
        return self


def load_principals(path: Path) -> list[Principal]:
    try:
        principals = TypeAdapter(list[Principal]).validate_json(path.read_bytes())
    except (OSError, ValueError):
        raise ValueError("Invalid environment principal configuration") from None
    if not principals or any(
        len({getattr(principal, key) for principal in principals}) != len(principals)
        for key in ("id", "token_sha256")
    ):
        raise ValueError("Environment principals require unique IDs and token digests")
    return principals


def authenticate_token(token: str, principals: list[Principal]) -> Principal:
    if 32 <= len(token) <= 256 and token.isascii() and token.isprintable() and " " not in token:
        digest = hashlib.sha256(token.encode()).hexdigest()
        for principal in principals:
            if hmac.compare_digest(principal.token_sha256, digest):
                return principal
    raise RequestError(401, "Invalid credentials")


def require_permission(actor: Principal, permission: Permission) -> None:
    if permission not in PERMISSIONS[actor.role]:
        raise RequestError(403, "Insufficient permissions")


def team_access(record, actor: Principal) -> None:
    if record["owner"] not in actor.teams:
        raise RequestError(404, "Environment request not found")

"""Load bounded environment intent from the checked-out Git commit."""

import json
import re
import subprocess
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .catalog import Slug
from .environments import PROFILES, Environment

CONFIG_PATH = "gitops/environments.json"
REPOSITORY = Path(__file__).resolve().parents[1]
MAX_BYTES = 64 * 1024


class Target(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    service: Slug
    environment: Environment
    max_pods: Annotated[int, Field(ge=1, le=20)]


class Configuration(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    version: Literal[1]
    targets: Annotated[list[Target], Field(min_length=1, max_length=100)]

    @model_validator(mode="after")
    def validate_targets(self):
        keys = {(target.service, target.environment) for target in self.targets}
        if len(keys) != len(self.targets):
            raise ValueError("Duplicate target")
        if any(target.max_pods > int(PROFILES[target.environment][2]) for target in self.targets):
            raise ValueError("Pod cap exceeds the Stage 2 environment limit")
        return self


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def validate_config(raw: bytes) -> Configuration:
    try:
        if len(raw) > MAX_BYTES:
            raise ValueError("Configuration exceeds the size limit")
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object)
        if type(data) is not dict or type(data.get("version")) is not int:
            raise ValueError("Invalid schema version")
        return Configuration.model_validate(data)
    except (ValueError, RecursionError):
        raise ValueError("Invalid GitOps configuration") from None


def git(*args):
    try:
        return subprocess.run(
            ["git", "--no-replace-objects", "-C", str(REPOSITORY), *args], capture_output=True, check=True, timeout=10,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        raise ValueError("Cannot load GitOps configuration from the local Git checkout") from None


def load_config(expected_revision: str | None):
    revision = git("rev-parse", "--verify", "HEAD^{commit}").strip().decode("ascii")
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", revision):
        raise ValueError("Cannot identify the GitOps commit")
    if expected_revision is not None and revision != expected_revision:
        raise ValueError("Reviewed revision must match the checked-out commit")

    entry = git("ls-tree", revision, "--", CONFIG_PATH).split()
    if len(entry) != 4 or entry[:2] != [b"100644", b"blob"] or entry[3] != CONFIG_PATH.encode():
        raise ValueError("GitOps configuration must be a tracked regular file in the checked-out commit")
    blob = f"{revision}:{CONFIG_PATH}"
    if int(git("cat-file", "-s", blob)) > MAX_BYTES:
        raise ValueError("Invalid GitOps configuration")
    return revision, validate_config(git("cat-file", "blob", blob))

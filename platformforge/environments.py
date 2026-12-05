"""Environment request data, policy, and infrastructure plans."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from .catalog import Slug

Environment = Literal["development", "staging", "production"]
OWNER_ANNOTATION = "platformforge.io/request-id"
PROFILES = {
    "development": ("1", "1Gi", "5"),
    "staging": ("2", "2Gi", "10"),
    "production": ("4", "4Gi", "20"),
}


class EnvironmentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    service: Slug
    environment: Environment


def request_namespace(service: str, request_id: str) -> str:
    return f"pf-{service[:18].rstrip('-')}-{request_id}"


def simulate_plan(record: dict) -> dict:
    try:
        request = EnvironmentRequest(service=record["service"], environment=record["environment"])
        request_id = record["id"]
        valid_identity = (
            str(UUID(request_id)) == request_id
            and record["namespace"] == request_namespace(request.service, request_id)
        )
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        raise ValueError("Invalid environment request for infrastructure planning") from error
    if not valid_identity:
        raise ValueError("Invalid infrastructure request identity or namespace")
    if request.environment == "production":
        raise ValueError("Infrastructure simulation supports development and staging only")
    return {
        "mode": "simulation",
        "request_id": request_id,
        "environment": request.environment,
        "manifests": manifests(record),
    }


def manifests(record: dict) -> dict[str, dict]:
    name = record["namespace"]
    owner = {OWNER_ANNOTATION: record["id"]}
    cpu, memory, pods = PROFILES[record["environment"]]

    def resource(kind: str, api_version: str = "v1", **fields) -> dict:
        return {
            "apiVersion": api_version,
            "kind": kind,
            "metadata": {"name": "platformforge", "namespace": name, "annotations": owner},
            **fields,
        }

    rbac = "rbac.authorization.k8s.io/v1"
    return {
        "namespace": {
            "apiVersion": "v1",
            "kind": "Namespace",
            "metadata": {
                "name": name,
                "annotations": owner,
                "labels": {
                    "pod-security.kubernetes.io/enforce": "restricted",
                    "pod-security.kubernetes.io/audit": "restricted",
                    "pod-security.kubernetes.io/warn": "restricted",
                },
            },
        },
        "quota": resource("ResourceQuota", spec={"hard": {
            "requests.cpu": cpu, "limits.cpu": cpu, "requests.memory": memory,
            "limits.memory": memory, "pods": pods,
        }}),
        "limits": resource("LimitRange", spec={"limits": [{
            "type": "Container",
            "defaultRequest": {"cpu": "100m", "memory": "128Mi"},
            "default": {"cpu": "250m", "memory": "256Mi"},
            "min": {"cpu": "50m", "memory": "64Mi"},
            "max": {"cpu": cpu, "memory": memory},
        }]}),
        "account": resource("ServiceAccount", automountServiceAccountToken=False),
        "role": resource("Role", rbac, rules=[{
            "apiGroups": [""], "resources": ["pods", "services"], "verbs": ["get", "list", "watch"],
        }]),
        "binding": resource("RoleBinding", rbac,
            subjects=[{"kind": "ServiceAccount", "name": "platformforge", "namespace": name}],
            roleRef={"apiGroup": "rbac.authorization.k8s.io", "kind": "Role", "name": "platformforge"},
        ),
    }

terraform {
  required_providers {
    kubernetes = {
      source = "hashicorp/kubernetes"
    }
  }
}

variable "plan_json" {
  type        = string
  description = "JSON produced by the PlatformForge offline planner."

  validation {
    condition = try(
      contains(["development", "staging"], jsondecode(var.plan_json).environment) &&
      can(regex("^pf-[a-z0-9-]+-[a-f0-9-]{36}$", jsondecode(var.plan_json).manifests.namespace.metadata.name)),
      false
    )
    error_message = "Use a generated development or staging plan for a PlatformForge namespace."
  }
}

locals {
  manifests = jsondecode(var.plan_json).manifests
  kinds = {
    quota   = "ResourceQuota"
    limits  = "LimitRange"
    account = "ServiceAccount"
    role    = "Role"
    binding = "RoleBinding"
  }
}

resource "kubernetes_manifest" "namespace" {
  manifest = local.manifests.namespace

  lifecycle {
    precondition {
      condition     = local.manifests.namespace.kind == "Namespace" && local.manifests.namespace.apiVersion == "v1"
      error_message = "Expected a core Namespace manifest."
    }
  }
}

resource "kubernetes_manifest" "resources" {
  for_each = local.kinds
  manifest = local.manifests[each.key]

  depends_on = [kubernetes_manifest.namespace]

  lifecycle {
    precondition {
      condition = (
        local.manifests[each.key].kind == each.value &&
        local.manifests[each.key].metadata.namespace == local.manifests.namespace.metadata.name
      )
      error_message = "Expected a generated namespaced manifest for this environment."
    }
  }
}

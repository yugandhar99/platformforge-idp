terraform {
  required_version = ">= 1.6, < 2.0"

  required_providers {
    kubernetes = {
      source = "hashicorp/kubernetes"
    }
  }
}

resource "kubernetes_manifest" "namespace" {
  manifest = local.manifests.namespace

  lifecycle {
    precondition {
      condition     = local.valid_plan
      error_message = "Use an unmodified PlatformForge development or staging plan with request-owned resources and the standard quota, Pod Security, and RBAC policy."
    }
  }
}

resource "kubernetes_manifest" "resources" {
  for_each = toset(["quota", "limits", "account", "role", "binding"])
  manifest = local.manifests[each.key]

  depends_on = [kubernetes_manifest.namespace]
}

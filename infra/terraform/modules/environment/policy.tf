variable "plan_json" {
  type        = string
  description = "A PlatformForge plan export or simulation for development or staging."
  sensitive   = true
  nullable    = false
}

locals {
  plan       = try(jsondecode(var.plan_json), null)
  namespace  = try(local.plan.manifests.namespace.metadata.name, "")
  request_id = try(local.plan.manifests.namespace.metadata.annotations["platformforge.io/request-id"], "")
  profiles = {
    development = { cpu = "1", memory = "1Gi", pods = "5" }
    staging     = { cpu = "2", memory = "2Gi", pods = "10" }
  }
  profile = try(local.profiles[local.plan.environment], null)
  cpu     = try(local.profile.cpu, "")
  memory  = try(local.profile.memory, "")
  name    = "platformforge"
  rbac    = "rbac.authorization.k8s.io"
  owner   = { "platformforge.io/request-id" = local.request_id }
  metadata = {
    name        = local.name
    namespace   = local.namespace
    annotations = local.owner
  }

  valid_plan = try(
    local.profile != null &&
    can(regex("^pf-[a-z0-9]([a-z0-9-]{0,16}[a-z0-9])?-[0-9a-f-]{36}$", local.namespace)) &&
    can(regex("^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", local.request_id)) &&
    endswith(local.namespace, "-${local.request_id}") &&
    try(local.plan.request_id, local.request_id) == local.request_id &&
    jsonencode(local.plan.manifests) == jsonencode(local.manifests),
    false
  )

  manifests = {
    namespace = {
      apiVersion = "v1"
      kind       = "Namespace"
      metadata = {
        name        = local.namespace
        annotations = local.owner
        labels = {
          "pod-security.kubernetes.io/enforce" = "restricted"
          "pod-security.kubernetes.io/audit"   = "restricted"
          "pod-security.kubernetes.io/warn"    = "restricted"
        }
      }
    }
    quota = {
      apiVersion = "v1"
      kind       = "ResourceQuota"
      metadata   = local.metadata
      spec = {
        hard = {
          "requests.cpu"    = local.cpu
          "limits.cpu"      = local.cpu
          "requests.memory" = local.memory
          "limits.memory"   = local.memory
          pods              = try(local.profile.pods, "")
        }
      }
    }
    limits = {
      apiVersion = "v1"
      kind       = "LimitRange"
      metadata   = local.metadata
      spec = {
        limits = [{
          type           = "Container"
          defaultRequest = { cpu = "100m", memory = "128Mi" }
          default        = { cpu = "250m", memory = "256Mi" }
          min            = { cpu = "50m", memory = "64Mi" }
          max            = { cpu = local.cpu, memory = local.memory }
        }]
      }
    }
    account = {
      apiVersion                   = "v1"
      kind                         = "ServiceAccount"
      metadata                     = local.metadata
      automountServiceAccountToken = false
    }
    role = {
      apiVersion = "${local.rbac}/v1"
      kind       = "Role"
      metadata   = local.metadata
      rules = [{
        apiGroups = [""]
        resources = ["pods", "services"]
        verbs     = ["get", "list", "watch"]
      }]
    }
    binding = {
      apiVersion = "${local.rbac}/v1"
      kind       = "RoleBinding"
      metadata   = local.metadata
      subjects   = [{ kind = "ServiceAccount", name = local.name, namespace = local.namespace }]
      roleRef    = { apiGroup = local.rbac, kind = "Role", name = local.name }
    }
  }
}

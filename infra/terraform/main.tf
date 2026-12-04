terraform {
  required_version = ">= 1.6, < 2.0"

  required_providers {
    kubernetes = {
      source  = "hashicorp/kubernetes"
      version = "~> 3.0"
    }
  }
}

variable "kubeconfig_path" {
  type        = string
  description = "Explicit path to the intended Kubernetes kubeconfig."
}

variable "kube_context" {
  type        = string
  description = "Explicit context for a disposable local kind cluster."

  validation {
    condition     = can(regex("^kind-[a-z0-9][a-z0-9-]*$", var.kube_context))
    error_message = "Select an explicit kind context."
  }
}

variable "plan_file" {
  type        = string
  description = "Path to the JSON plan exported by PlatformForge."
}

provider "kubernetes" {
  config_path    = var.kubeconfig_path
  config_context = var.kube_context
}

module "environment" {
  source    = "./modules/environment"
  plan_json = file(var.plan_file)
}

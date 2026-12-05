# These plan runs use a mock provider and never connect to Kubernetes.
mock_provider "kubernetes" {}

variables {
  kubeconfig_path = abspath("examples/development.simulation.json")
  kube_context    = "kind-simulation"
  plan_file       = "examples/development.simulation.json"
}

run "development" {
  command = plan
}

run "staging" {
  command = plan

  variables {
    plan_file = "examples/staging.simulation.json"
  }
}

run "reject_non_kind_context" {
  command = plan

  variables {
    kube_context = "production"
  }

  expect_failures = [var.kube_context]
}

run "reject_missing_plan_file" {
  command = plan

  variables {
    plan_file = "examples/missing.json"
  }

  expect_failures = [var.plan_file]
}

run "reject_missing_kubeconfig" {
  command = plan

  variables {
    kubeconfig_path = "examples/missing-kubeconfig"
  }

  expect_failures = [var.kubeconfig_path]
}

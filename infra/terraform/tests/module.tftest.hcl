mock_provider "kubernetes" {}

variables {
  fixture = jsondecode(file("examples/development.simulation.json"))
}

run "reject_production" {
  command = plan

  module {
    source = "./modules/environment"
  }

  variables {
    plan_json = jsonencode(merge(var.fixture, { environment = "production" }))
  }

  expect_failures = [kubernetes_manifest.namespace]
}

run "reject_invalid_json" {
  command = plan

  module {
    source = "./modules/environment"
  }

  variables {
    plan_json = "{"
  }

  expect_failures = [kubernetes_manifest.namespace]
}

run "reject_wildcard_rbac" {
  command = plan

  module {
    source = "./modules/environment"
  }

  variables {
    plan_json = jsonencode(merge(var.fixture, {
      manifests = merge(var.fixture.manifests, {
        role = merge(var.fixture.manifests.role, {
          rules = [{ apiGroups = ["*"], resources = ["*"], verbs = ["*"] }]
        })
      })
    }))
  }

  expect_failures = [kubernetes_manifest.namespace]
}

run "reject_token_automount" {
  command = plan

  module {
    source = "./modules/environment"
  }

  variables {
    plan_json = jsonencode(merge(var.fixture, {
      manifests = merge(var.fixture.manifests, {
        account = merge(var.fixture.manifests.account, { automountServiceAccountToken = true })
      })
    }))
  }

  expect_failures = [kubernetes_manifest.namespace]
}

run "reject_unowned_request" {
  command = plan

  module {
    source = "./modules/environment"
  }

  variables {
    plan_json = jsonencode(merge(var.fixture, { request_id = "00000000-0000-4000-8000-000000000099" }))
  }

  expect_failures = [kubernetes_manifest.namespace]
}

run "accept_original_cli_export" {
  command = plan

  module {
    source = "./modules/environment"
  }

  variables {
    plan_json = jsonencode({
      environment = var.fixture.environment
      manifests   = var.fixture.manifests
    })
  }
}

run "reject_widened_quota" {
  command = plan

  module {
    source = "./modules/environment"
  }

  variables {
    plan_json = jsonencode(merge(var.fixture, {
      manifests = merge(var.fixture.manifests, {
        quota = merge(var.fixture.manifests.quota, {
          spec = { hard = merge(var.fixture.manifests.quota.spec.hard, { pods = "100" }) }
        })
      })
    }))
  }

  expect_failures = [kubernetes_manifest.namespace]
}

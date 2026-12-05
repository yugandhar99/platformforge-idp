# Stage 4 · Infrastructure Automation

PlatformForge supports deterministic Kubernetes simulations for existing development and staging requests and a provider-backed Terraform preview for an existing, disposable kind cluster. Development quotas are 1 CPU, 1 GiB memory, and 5 pods. Staging quotas are 2 CPU, 2 GiB memory, and 10 pods.

## Architecture and controls

- The operator CLI reads the request from SQLite in a read-only transaction using the existing `plan` permission and team boundary. It renders the same six manifests as the Stage 2 API and operator. Simulation is available before approval and leaves request status and audit history unchanged.
- The Terraform root loads a JSON file and configures the locked Kubernetes provider for an explicit kubeconfig and kind context. The reusable environment module checks the request UUID and namespace, then compares the submitted manifests against the allowed development or staging configuration. It uses policy-defined objects as provider inputs. The module accepts the original CLI and API export formats as well as the labeled simulation.
- Each environment uses restricted Pod Security labels, a ResourceQuota, per-container defaults and bounds, and a ServiceAccount with token automount disabled. The Role grants `get`, `list`, and `watch` for Pods and Services in the request namespace. The RoleBinding references only that Role and ServiceAccount. Additional fields, resources, permissions, or changed quotas in submitted manifests fail the Terraform policy check.
- CI verifies the CLI download checksum and reads the checked-in provider lock. Its Terraform job runs formatting, initialization without a remote backend, validation, and mock-provider tests with `command = plan`. Python, Docker, and Trivy gates also run. CI needs no kubeconfig or cloud credentials.

## Simulate an existing request

Use the request UUID, principals configuration, and authorization header from [STAGE2.md](STAGE2.md) and [STAGE3.md](STAGE3.md). From the repository root, with the venv active:

```bash
umask 077
python -m platformforge.environment_operator \
  --db .platformforge/requests.db \
  --authorization-file .platformforge/requester.header \
  simulate "$request_id" > .platformforge/stage4.simulation.json
```

The JSON includes `"mode": "simulation"`. The same request and policy produce byte-identical output. Invalid requests and planning failures exit nonzero without emitting plan JSON. The [development example](infra/terraform/examples/development.simulation.json) and [staging example](infra/terraform/examples/staging.simulation.json) use synthetic UUIDs and show the complete simulated output. The Python suite regenerates them in memory and checks their bytes. Simulations make zero Kubernetes calls and cannot report drift, API admission behavior, or actual availability.

## Run a real Terraform preview

The provider-backed preview remains unverified. The 12 passing mock plans exercise module policy without contacting a live Kubernetes API. A real preview requires provider schema discovery against the selected cluster.

Use a trusted, single-context kubeconfig for an existing disposable kind cluster. Verify the context and API endpoint independently because the `kind-` prefix is a naming check. Use a dedicated read-only identity with the discovery access required by the provider. Keep the kubeconfig, credentials, and any Terraform state or output from real requests private. Start with an empty local Terraform state and an unused request namespace outside Stage 2 operator ownership. Use a clean environment without Kubernetes provider overrides, Terraform CLI argument overrides, or variable override files.

```bash
terraform -chdir=infra/terraform init -backend=false -lockfile=readonly -input=false
terraform -chdir=infra/terraform plan -input=false -refresh=false \
  -var="plan_file=$PWD/.platformforge/stage4.simulation.json" \
  -var="kube_context=$local_context" \
  -var="kubeconfig_path=$local_kubeconfig"
```

The resulting Terraform CLI output is a real provider-backed plan. The Kubernetes provider uses the selected cluster for schema discovery even with `-refresh=false`. The preview skips state refresh and leaves cluster resources and the PlatformForge request lifecycle untouched. Its result depends on the provider, cluster schema, and local Terraform state. The command prints the preview to the terminal. PlatformForge approval is enforced by the existing environment operator. Terraform accepts a local file and has no connection to approval or audit records.

## Verification

```bash
.venv/bin/python -m pip check
.venv/bin/python -m unittest discover -s tests -v
terraform -chdir=infra/terraform fmt -check -recursive
terraform -chdir=infra/terraform init -backend=false -lockfile=readonly -input=false
terraform -chdir=infra/terraform validate -no-color
terraform -chdir=infra/terraform test -no-color
```

During Stage 4, the local Alpine build and readiness smoke check passed, and all 30 Python tests passed in both the venv and runtime image. Terraform 1.17.2 passed formatting, backend-free initialization, and validation. All 12 mock-provider plan tests passed.

```bash
docker build --pull --no-cache --tag platformforge:stage4-local .
docker run --rm --network none \
  --mount "type=bind,src=$PWD/tests,dst=/tests,readonly" \
  --mount "type=bind,src=$PWD/infra/terraform/examples,dst=/infra/terraform/examples,readonly" \
  platformforge:stage4-local python -m unittest discover -s /tests -v
scripts/smoke.sh platformforge:stage4-local

scripts/install-trivy.sh artifacts/bin
scan_dir=$(mktemp -d "$PWD/artifacts/stage4-verify.XXXXXX")
mkdir -p "$scan_dir/source" "$scan_dir/manifests"
git ls-files -z --cached --others --exclude-standard | tar --null -T - -cf "$scan_dir/source.tar"
tar -xf "$scan_dir/source.tar" -C "$scan_dir/source"
artifacts/bin/trivy fs --scanners vuln,secret --pkg-types library --exit-code 1 --timeout 5m "$scan_dir/source"
artifacts/bin/trivy image --image-src docker --scanners vuln --severity HIGH,CRITICAL \
  --exit-code 1 --timeout 5m platformforge:stage4-local
artifacts/bin/trivy config --skip-check-update --exit-code 1 "$scan_dir/source/infra/terraform"
.venv/bin/python - "$scan_dir/manifests" <<'PYSCAN'
import json
import sys
from pathlib import Path

destination = Path(sys.argv[1])
for fixture in Path("infra/terraform/examples").glob("*.simulation.json"):
    plan = json.loads(fixture.read_text())
    for kind, manifest in plan["manifests"].items():
        (destination / f"{plan['environment']}-{kind}.yaml").write_text(json.dumps(manifest))
PYSCAN
artifacts/bin/trivy config --skip-check-update --exit-code 1 "$scan_dir/manifests"
```

Trivy 0.77.0 reported zero dependency vulnerabilities, zero detected secrets in the source scan, and zero HIGH or CRITICAL findings in the Alpine image. The embedded configuration checks found zero misconfigurations in Terraform or the 12 rendered Kubernetes manifests.

The restricted runner blocked the Terraform plugin and asyncio event-loop sockets. Local validation and the full Python suite passed with those sockets enabled. The [Stage 4 hosted run](https://github.com/yugandhar99/platformforge-idp/actions/runs/47457606991) passed on `e5e2f18`. The final audit confirmed that all five jobs passed on `be86d11`, including Terraform validation and mock plans. It also confirmed 41 host Python tests and 12 mock plans locally. [Successful main run](https://github.com/yugandhar99/platformforge-idp/actions/runs/47466805849) · [Stage 5 observability and release controls](STAGE5.md)

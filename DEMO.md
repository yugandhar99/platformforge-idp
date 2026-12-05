# PlatformForge demo

The default walkthrough uses loopback HTTP, synthetic fixtures, and temporary test state. It needs neither Docker nor Kubernetes access.

## Offline with respect to Kubernetes

1. **Discover a service.** Start the catalog-only API using the [README quick start](README.md#quick-start). Show readiness and retrieve the example service and its owner.

   ```bash
   curl -fsS http://127.0.0.1:8000/readyz
   curl -fsS http://127.0.0.1:8000/api/v1/services/platform-catalog
   ```

   Expect a ready response and the `platform-catalog` service owned by `platform`. Stop the server with Ctrl+C when done.

2. **Exercise request and approval behavior.** From the repository root with the venv active, run the environment workflow tests. The API tests use temporary local data, and lifecycle tests use a simulated cluster. Point out the idempotent request replay, cross-team denial, and separate approval tests. For an interactive request, use the [Stage 2 local API walkthrough](STAGE2.md#run-the-local-api) in a fresh private demo checkout. It creates local demo credentials and records, so keep shell tracing off and leave those files out of screen sharing.

   ```bash
   python -m unittest discover -s tests -p 'test_environments.py' -v
   ```

3. **Inspect a deterministic infrastructure plan.** Compare the sanitized [development](infra/terraform/examples/development.simulation.json) and [staging](infra/terraform/examples/staging.simulation.json) simulations. The command below prints only the simulation mode, environment, and hard quota. Both fixtures include the same six resource kinds, with different resource budgets.

   ```bash
   python - <<'PY'
   import json
   from pathlib import Path

   for environment in ("development", "staging"):
       path = Path(f"infra/terraform/examples/{environment}.simulation.json")
       plan = json.loads(path.read_text())
       quota = plan["manifests"]["quota"]["spec"]["hard"]
       print(plan["mode"], environment, quota)
   PY
   python -m unittest discover -s tests -p 'test_infrastructure.py' -v
   ```

   Expect pod limits of 5 and 10 respectively. The tests verify deterministic output and that simulation never invokes kubectl. If you created a request in step 2, the [simulation CLI](STAGE4.md#simulate-an-existing-request) can render it before approval.

4. **Show reconciliation without cluster access.** Run the test that previews drift, applies the quota change to a simulated cluster, and returns `noop` on a second execution.

   ```bash
   python -m unittest discover -s tests -p 'test_gitops.py' -v
   ```

   The tests also cover protected drift and a rejected concurrent update. For a Terraform policy walkthrough, use the [mock test commands](STAGE4.md#verification). Initial Terraform setup may download the locked provider. The mock plans make no cluster connection.

## Local observability walkthrough

Use the monitoring stack only on a trusted loopback host because Grafana retains a HIGH OpenFGA finding. [Monitoring security record](deploy/observability/SECURITY.md)

Start the [Stage 5 Compose stack](STAGE5.md#run-the-local-monitoring-stack), then run the labeled catalog traffic generator. Open the provisioned Grafana dashboard to see successful catalog requests, deliberate 422 responses, and API timing. The [outage drill](STAGE5.md#alert-drill-and-runbooks) stops only the Compose API and walks through pending, firing, and resolved alert states. It uses no cluster credentials.

## Optional live Kind walkthrough

Run the commands in the linked guides only with explicit authorization for the intended disposable Kind cluster, including reads, writes, and cleanup. Verify the API endpoint and context independently and leave production opt-in unset.

1. Use [Stage 2 planning and provisioning](STAGE2.md#planning-provisioning-and-cleanup) to approve and apply a fresh `platform-catalog` development request with the bootstrap credential. Record the request and cluster identifiers privately.
2. Follow the [Stage 3 live procedure](STAGE3.md#final-live-verification-on-a-disposable-cluster) to install the reviewed access plan for a dedicated user and check its allowed and denied Kubernetes actions. Use the scoped context and full reviewed commit ID to preview. Preview reads Kubernetes and writes a local audit event.
3. With execution authorized, reconcile once and repeat. Expect `drift → applied → noop` and a pod cap change from 5 to 4. Check the audit result for the reviewed revision. Use the bootstrap context to remove temporary permissions and the test namespace, then confirm cleanup.
4. Present the [provider-backed Terraform preview](STAGE4.md#run-a-real-terraform-preview) as a separate, unverified path. It needs explicit permission for cluster schema discovery even with refresh disabled. Use a separate unused namespace and local state. This walkthrough ends at preview.

The earlier Kind walkthrough reported scoped allow/deny checks, the pod cap change, audit entries, and cleanup. The final audit independently repeated the simulated GitOps checks. It did not perform Kubernetes operations or independently verify live execution output. [Verification evidence](README.md#verification-evidence)

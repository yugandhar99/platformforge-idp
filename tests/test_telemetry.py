import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from platformforge.environment_store import Store
from platformforge.main import create_app
from platformforge.telemetry import LOGGER, Metrics

ROOT = Path(__file__).resolve().parents[1]


class TelemetryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.enterContext(patch.dict(os.environ, {"PLATFORMFORGE_DEMO_TELEMETRY": "1"}))
        self.app = create_app()

        @self.app.get("/api/v1/failure")
        async def broken():
            raise RuntimeError("private-upstream-password")

        await self.enterAsyncContext(self.app.router.lifespan_context(self.app))

    async def call(self, path, query=b"", method="GET"):
        responses = []

        async def send(message):
            responses.append(message)

        async def receive():
            return {"type": "http.request", "body": b""}

        await self.app({
            "type": "http", "method": method, "path": path, "query_string": query, "scheme": "http",
            "headers": [(b"authorization", b"Bearer private-token"), (b"x-correlation-id", b"user-id"),
                        (b"x-platformforge-demo", b"local")],
        }, receive, send)
        return responses[0], b"".join(item.get("body", b"") for item in responses).decode()

    async def test_bounded_metrics_and_latency(self):
        await self.call("/api/v1/services/private-slug")
        await self.call("/private-unmatched", method="PRIVATE")
        await self.call("/readyz")
        await self.call("/metrics")
        headers, metrics = await self.call("/metrics")
        self.assertIn(b"text/plain; version=0.0.4", dict(headers["headers"])[b"content-type"])
        self.assertIn('route="/api/v1/services/{slug}",status="4xx",traffic="demo"} 1', metrics)
        self.assertIn('method="OTHER",route="unmatched",status="4xx"', metrics)
        self.assertIn('route="/readyz",le="+Inf"} 1', metrics)
        self.assertIn("platformforge_ready 1\n", metrics)
        for value in ("private", 'route="/metrics"'):
            self.assertNotIn(value, metrics)

    async def test_structured_logs_and_error_sanitization(self):
        with self.assertLogs(LOGGER, level="INFO") as captured:
            start, result = await self.call("/api/v1/failure", b"query=private-query")
            await self.call("/api/v1/services/private-slug")
        events = [json.loads(record.getMessage()) for record in captured.records]
        self.assertEqual(start["status"], 500)
        self.assertEqual(json.loads(result), {"detail": "Internal server error"})
        self.assertEqual(events[0]["error_code"], "internal_error")
        self.assertEqual(events[0]["correlation_id"], dict(start["headers"])[b"x-correlation-id"].decode())
        self.assertEqual(events[1]["status"], "rejected")
        self.assertNotIn("private", str(events))
        self.assertNotIn("user-id", str(events))
        self.assertIn("platformforge_http_server_errors_total 1", (await self.call("/metrics"))[1])

    async def test_outcomes_use_committed_allowlisted_events(self):
        with TemporaryDirectory() as directory:
            store = Store(Path(directory) / "requests.db")
            store.initialize()
            self.app.state.environment_store = store
            with store.transaction(write=True) as db:
                store.event(db, "request-secret", "operator-secret", "provisioned")
                store.event(db, "request-secret", "operator-secret", "gitops_reconciliation", outcome="blocked")
                store.event(db, "request-secret", "operator-secret", "gitops_reconciliation", outcome="secret-value")
            with self.assertRaises(RuntimeError), store.transaction(write=True) as db:
                store.event(db, "request-secret", "operator-secret", "deleted")
                raise RuntimeError
            body = Metrics().render(self.app)
        self.assertIn('platformforge_provisioning_outcomes_total{outcome="provisioned"} 1', body)
        self.assertIn('platformforge_provisioning_outcomes_total{outcome="deleted"} 0', body)
        self.assertIn('platformforge_gitops_outcomes_total{outcome="blocked"} 1', body)
        self.assertNotIn("secret", body)


class DashboardTests(unittest.TestCase):
    def test_dashboard_queries_match_metrics(self):
        path = ROOT / "deploy/observability/grafana/dashboards/overview.json"
        dashboard = json.loads(path.read_text())
        self.assertEqual(dashboard["uid"], "platformforge-local")
        self.assertEqual(len({panel["id"] for panel in dashboard["panels"]}), 6)
        self.assertTrue(all(panel["datasource"]["uid"] == "platformforge-prometheus"
                            for panel in dashboard["panels"]))
        queries = " ".join(target["expr"] for panel in dashboard["panels"] for target in panel["targets"])
        for metric in ("up", "platformforge_ready", "platformforge_http_requests_total",
                       "platformforge_http_request_duration_seconds_bucket",
                       "platformforge_gitops_outcomes_total", "platformforge_provisioning_outcomes_total"):
            self.assertIn(metric, queries)

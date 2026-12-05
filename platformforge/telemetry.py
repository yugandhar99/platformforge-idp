"""Bounded Prometheus metrics and JSON application events."""

import json
import logging
from collections import Counter
from datetime import UTC, datetime
from threading import Lock
from time import perf_counter
from uuid import uuid4

from fastapi.responses import JSONResponse
from starlette.datastructures import Headers, MutableHeaders

LOGGER = logging.getLogger("platformforge.events")
BUCKETS = (0.005, 0.025, 0.1, 0.25, 0.5, 1, 2.5, 5, float("inf"))
PROVISIONING = ("provisioned", "failed", "deleted", "deletion_failed", "cluster_verification_failed")
GITOPS = ("drift", "noop", "applied", "blocked", "failed")


def event(name, status, correlation_id, **fields):
    LOGGER.log(logging.ERROR if status == "error" else logging.INFO, json.dumps({
        "timestamp": datetime.now(UTC).isoformat(), "event": name, "status": status,
        "correlation_id": correlation_id, **fields,
    }))


def sample(name, value, **labels):
    dimensions = ",".join(f'{key}="{label}"' for key, label in labels.items())
    return f"{name}{{{dimensions}}} {value}" if labels else f"{name} {value}"


class Metrics:
    def __init__(self):
        self.lock = Lock()
        self.requests = Counter()
        self.server_errors = 0
        self.latency = {}

    def observe(self, method, route, status, elapsed, traffic):
        with self.lock:
            self.requests[method, route, f"{status // 100}xx", traffic] += 1
            self.server_errors += status >= 500
            buckets, total = self.latency.setdefault(route, ([0] * len(BUCKETS), 0.0))
            for index, bound in enumerate(BUCKETS):
                if elapsed <= bound:
                    buckets[index] += 1
            self.latency[route] = (buckets, total + elapsed)

    def render(self, application):
        result = ["# TYPE platformforge_http_requests_total counter"]
        with self.lock:
            for (method, route, status, traffic), count in sorted(self.requests.items()):
                result.append(sample("platformforge_http_requests_total", count,
                                     method=method, route=route, status=status, traffic=traffic))
            result.extend(("# TYPE platformforge_http_server_errors_total counter",
                           sample("platformforge_http_server_errors_total", self.server_errors)))
            result.append("# TYPE platformforge_http_request_duration_seconds histogram")
            for route, (buckets, total) in sorted(self.latency.items()):
                prefix = "platformforge_http_request_duration_seconds"
                for bound, count in zip(BUCKETS, buckets):
                    result.append(sample(prefix + "_bucket", count, route=route,
                                         le="+Inf" if bound == float("inf") else str(bound)))
                result.append(sample(prefix + "_sum", total, route=route))
                result.append(sample(prefix + "_count", buckets[-1], route=route))
        result.extend(("# TYPE platformforge_ready gauge",
                       sample("platformforge_ready", int(application.state.catalog is not None))))
        store = getattr(application.state, "environment_store", None)
        if store is not None:
            result.extend(outcomes(store))
        return "\n".join(result) + "\n"


def outcomes(store):
    # Count committed audit events from both operator processes without a shared memory exporter.
    with store.transaction() as db:
        provisioning = dict(db.execute(
            "SELECT action, count(*) FROM audit WHERE action IN (?, ?, ?, ?, ?) GROUP BY action", PROVISIONING,
        ))
        reconciliations = dict(db.execute("""
            SELECT CASE WHEN json_valid(details) THEN json_extract(details, '$.outcome') END, count(*)
            FROM audit WHERE action = 'gitops_reconciliation' GROUP BY 1
        """))
    for name, allowed, counts in (
        ("platformforge_provisioning_outcomes_total", PROVISIONING, provisioning),
        ("platformforge_gitops_outcomes_total", GITOPS, reconciliations),
    ):
        yield f"# TYPE {name} counter"
        for outcome in allowed:
            yield sample(name, counts.get(outcome, 0), outcome=outcome)


class RequestTelemetry:
    def __init__(self, app, metrics, demo):
        self.app = app
        self.metrics = metrics
        self.demo = demo

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        correlation_id = uuid4().hex
        started = perf_counter()
        status = None
        error_code = None

        async def send_response(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                MutableHeaders(scope=message)["X-Correlation-ID"] = correlation_id
            await send(message)

        try:
            await self.app(scope, receive, send_response)
        except Exception:
            error_code = "internal_error"
            if status is None:
                response = JSONResponse({"detail": "Internal server error"}, status_code=500)
                await response(scope, receive, send_response)
            else:
                # The response is already committed. End the stream without leaking exception text.
                raise RuntimeError("Response stream failed") from None
        finally:
            route = getattr(scope.get("route"), "path", "unmatched")
            if route != "/metrics":
                traffic = "demo" if self.demo and Headers(scope=scope).get(
                    "x-platformforge-demo"
                ) == "local" else "regular"
                method = scope["method"]
                if method not in {"GET", "POST", "DELETE", "PUT", "PATCH", "HEAD", "OPTIONS"}:
                    method = "OTHER"
                elapsed = perf_counter() - started
                final_status = status or 500
                self.metrics.observe(method, route, final_status, elapsed, traffic)
                event("http_request", "error" if error_code or final_status >= 500 else
                      "rejected" if final_status >= 400 else "ok", correlation_id,
                      method=method, route=route, status_code=final_status, traffic=traffic,
                      duration_ms=round(elapsed * 1000, 3), error_code=error_code)

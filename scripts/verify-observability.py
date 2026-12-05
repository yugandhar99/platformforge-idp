"""Verify live PlatformForge queries and capture the provisioned Grafana dashboard."""

import argparse
import json
import math
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import ProxyHandler, build_opener

from playwright.sync_api import sync_playwright

DASHBOARD = Path("deploy/observability/grafana/dashboards/overview.json")
PROMETHEUS = "http://127.0.0.1:19090"
GRAFANA = "http://127.0.0.1:13000"
OPENER = build_opener(ProxyHandler({}))


def get(path):
    with OPENER.open(PROMETHEUS + path, timeout=5) as response:
        return json.load(response)["data"]


def verify_queries(dashboard):
    targets = get("/api/v1/targets")["activeTargets"]
    assert len(targets) == 1 and targets[0]["health"] == "up", "PlatformForge scrape is down"
    for panel in dashboard["panels"]:
        for target in panel["targets"]:
            result = get("/api/v1/query?" + urlencode({"query": target["expr"]}))["result"]
            assert result and any(math.isfinite(float(row["value"][1])) for row in result), panel["title"]
        print(f"Prometheus: {panel['title']} returned samples", flush=True)
    demo = get("/api/v1/query?" + urlencode({
        "query": 'sum(platformforge_http_requests_total{traffic="demo",status="4xx"})',
    }))["result"]
    assert demo and float(demo[0]["value"][1]) > 0, "Run the demo traffic before verification"


def capture(dashboard, output):
    password = Path(".platformforge/observability/grafana-password").read_text().strip()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 1510, "height": 1150}, device_scale_factor=1,
                                locale="en-US")
        page.goto(GRAFANA + "/login", wait_until="domcontentloaded")
        page.locator('input[name="user"]').fill("platformforge-admin")
        page.locator('input[name="password"]').fill(password)
        page.get_by_role("button", name="Log in").click()
        page.wait_for_url(lambda url: "/login" not in url)
        page.goto(GRAFANA + f"/d/{dashboard['uid']}?from=now-5m&to=now", wait_until="domcontentloaded")
        for panel in dashboard["panels"]:
            title = panel["title"]
            page.get_by_text(title, exact=True).first.wait_for()
        page.wait_for_function(
            "expected => document.querySelectorAll('.uplot canvas').length >= expected",
            arg=len(dashboard["panels"]),
        )
        assert page.get_by_text("No data", exact=True).count() == 0
        output.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=output, full_page=True, animations="disabled")
        print(f"Grafana: {len(dashboard['panels'])} panels rendered. Screenshot saved to {output}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("docs/images/observability-dashboard.png"))
    args = parser.parse_args()
    definition = json.loads(DASHBOARD.read_text())
    verify_queries(definition)
    capture(definition, args.output)

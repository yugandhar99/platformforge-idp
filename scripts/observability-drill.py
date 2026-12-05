"""Stop and recover only the local Compose API, observing the real Prometheus alert."""

import json
import subprocess
from time import monotonic, sleep
from urllib.request import ProxyHandler, build_opener

OPENER = build_opener(ProxyHandler({}))


def wait_for(state, timeout):
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        with OPENER.open("http://127.0.0.1:19090/api/v1/alerts", timeout=3) as reply:
            alerts = json.load(reply)["data"]["alerts"]
        matching = [alert["state"] for alert in alerts
                    if alert["labels"]["alertname"] == "PlatformForgeUnavailable"]
        if (state in matching) if state else (not matching):
            print(f"LOCAL OUTAGE DRILL: alert {state or 'resolved'}", flush=True)
            return
        sleep(3)
    raise RuntimeError(f"Alert did not reach {state or 'resolved'}")


def compose(*args):
    subprocess.run(["docker", "compose", *args], check=True)


if __name__ == "__main__":
    wait_for(None, 20)
    print("LOCAL OUTAGE DRILL: stopping the PlatformForge Compose API", flush=True)
    try:
        compose("stop", "api")
        wait_for("pending", 30)
        wait_for("firing", 145)
    finally:
        compose("start", "api")
    wait_for(None, 30)

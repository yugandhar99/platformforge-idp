"""Generate labeled local API traffic or initialize private Compose inputs."""

import argparse
import hashlib
import json
import secrets
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener


def initialize():
    directory = Path(".platformforge/observability")
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory.chmod(0o700)
    files = {
        "grafana-password": secrets.token_urlsafe(32),
        # Discard the random token. The demo only needs a fresh audit store for zero-valued counters.
        "demo-principals.json": json.dumps([{
            "id": "local-demo", "role": "requester", "teams": ["platform"],
            "token_sha256": hashlib.sha256(secrets.token_bytes(32)).hexdigest(),
        }]),
    }
    for name, content in files.items():
        path = directory / name
        try:
            with path.open("x") as handle:
                handle.write(content)
        except FileExistsError:
            continue
        # Compose bind-mounted secrets must be readable by the non-root containers.
        path.chmod(0o444)


def traffic(seconds):
    print("LOCAL DEMO TRAFFIC: catalog requests and intentional HTTP 422 responses", flush=True)
    opener = build_opener(ProxyHandler({}))
    errors = 0
    deadline = time.monotonic() + seconds
    index = 0
    while time.monotonic() < deadline:
        index += 1
        invalid = index % 8 == 0
        path = "/api/v1/services?limit=0" if invalid else "/api/v1/services"
        request = Request("http://127.0.0.1:18080" + path, headers={"X-PlatformForge-Demo": "local"})
        try:
            with opener.open(request, timeout=2) as response:
                if invalid or response.status != 200:
                    raise RuntimeError("Unexpected demo response")
        except HTTPError as error:
            with error:
                if not invalid or error.code != 422:
                    raise
            errors += 1
        time.sleep((0.12, 0.24, 0.4)[(index // 100) % 3])
    print(f"LOCAL DEMO COMPLETE: {index} requests, {errors} intentional HTTP 422 responses")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("init", "traffic"))
    parser.add_argument("--seconds", type=int, default=150)
    args = parser.parse_args()
    if args.action == "init":
        initialize()
    else:
        if not 1 <= args.seconds <= 900:
            parser.error("--seconds must be 1 through 900")
        traffic(args.seconds)

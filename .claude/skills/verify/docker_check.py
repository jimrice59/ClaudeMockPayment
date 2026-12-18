"""Docker build-and-run check for MockPay.

Builds the image from ./Dockerfile under a throwaway tag, runs it on a free host
port with an anonymous volume, waits for the HEALTHCHECK, and hits a few
endpoints. It removes only the container and image it created, so it never
touches the compose stack, the `mockpay-data` volume, or a dev server on :8000.

    .venv/bin/python .claude/skills/verify/docker_check.py

Exit 0 = passed, 1 = a check failed, 3 = skipped (Docker CLI or daemon unavailable).
"""

import json
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SKIP = 3
RESULTS: list[bool] = []


def check(ok: bool, label: str, detail: str = "") -> bool:
    RESULTS.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f"  -- {detail}" if detail and not ok else ""))
    return bool(ok)


def docker(*args: str, timeout: int = 60) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def http(method: str, url: str, body: dict | None = None) -> tuple[int, str]:
    req = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body else None)
    req.add_header("Authorization", "Bearer sk_test_demo")
    if body:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def main() -> int:
    if not shutil.which("docker"):
        print("SKIP  docker CLI not found")
        return SKIP
    if docker("info", timeout=20).returncode != 0:
        print("SKIP  Docker daemon not running")
        return SKIP

    tag = f"mockpay-verify:{uuid.uuid4().hex[:8]}"
    name = f"mockpay-verify-{uuid.uuid4().hex[:8]}"
    container_started = False
    try:
        start = time.monotonic()
        build = docker("build", "-q", "-t", tag, str(ROOT), timeout=600)
        if not check(build.returncode == 0, f"image builds ({time.monotonic() - start:.0f}s)",
                     "\n" + "\n".join((build.stdout + build.stderr).strip().splitlines()[-25:])):
            return 1

        port = free_port()
        run = docker("run", "-d", "--name", name, "-p", f"127.0.0.1:{port}:8000", "-v", "/app/data", tag)
        container_started = run.returncode == 0
        if not check(container_started, "container starts", run.stderr.strip()):
            return 1

        status = ""
        for _ in range(60):
            status = docker("inspect", "-f", "{{.State.Health.Status}}", name).stdout.strip()
            if status in ("healthy", "unhealthy"):
                break
            time.sleep(1)
        if not check(status == "healthy", "healthcheck reports healthy", f"status={status!r}"):
            return 1

        user = docker("exec", name, "id", "-u").stdout.strip()
        check(user not in ("", "0"), "runs as non-root user", f"uid={user!r}")

        base = f"http://127.0.0.1:{port}"
        code, _ = http("GET", f"{base}/dashboard")
        check(code == 200, "GET /dashboard 200", f"got {code}")
        code, body = http("GET", f"{base}/v1/payments")
        check(code == 200 and len(json.loads(body)) == 3, "seeded on start (3 payments)", f"{code} {body[:200]}")
        code, body = http("POST", f"{base}/v1/payments",
                          {"amount_cents": 500, "source_token": "tok_visa", "idempotency_key": "docker-verify"})
        check(code == 201, "POST /v1/payments tok_visa 201", f"{code} {body[:200]}")

        deliveries: list = []
        for _ in range(20):
            deliveries = json.loads(http("GET", f"{base}/v1/webhooks/deliveries")[1])
            if deliveries:
                break
            time.sleep(0.25)
        check(bool(deliveries) and deliveries[0].get("succeeded"),
              "webhook delivered to in-container sink", json.dumps(deliveries[:1])[:300])
        return 0 if all(RESULTS) else 1
    finally:
        if container_started and not all(RESULTS):
            logs = docker("logs", "--tail", "40", name)
            print("--- container logs (last 40 lines) ---\n" + (logs.stdout + logs.stderr).strip())
        docker("rm", "-f", "-v", name)
        docker("rmi", "-f", tag)
        print(f"{sum(RESULTS)}/{len(RESULTS)} docker checks passed")


if __name__ == "__main__":
    sys.exit(main())

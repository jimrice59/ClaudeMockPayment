"""End-to-end smoke test for MockPay against a real uvicorn process.

Uses a throwaway SQLite DB and free ports, so it never touches ./data/payments.db
or a dev server on :8000. Run from the repo root with the project venv:

    .venv/bin/python .claude/skills/verify/smoke.py

Exit code 0 = all checks passed.
"""

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from app.services.webhooks import verify_signature  # noqa: E402

RESULTS: list[tuple[bool, str]] = []


def check(ok: bool, label: str, detail: str = "") -> bool:
    RESULTS.append((bool(ok), label))
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f"  -- {detail}" if detail and not ok else ""))
    return bool(ok)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Receiver(BaseHTTPRequestHandler):
    """Stand-in merchant webhook endpoint that records raw bodies + headers."""

    received: list[dict] = []

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode()
        Receiver.received.append({"headers": {k.lower(): v for k, v in self.headers.items()}, "body": body})
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"ok":true}')

    def log_message(self, *args):
        pass


def wait_for(fn, timeout=10.0, interval=0.1):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if fn():
                return True
        except Exception:
            pass
        time.sleep(interval)
    return False


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="mockpay-verify-"))
    app_port, recv_port, dead_port = free_port(), free_port(), free_port()
    base = f"http://127.0.0.1:{app_port}"
    env = {
        **os.environ,
        "MOCKPAY_DATABASE_URL": f"sqlite:///{tmp}/payments.db",
        "MOCKPAY_SEED_WEBHOOK_URL": f"{base}/webhook-sink",
    }
    py = sys.executable

    # --- Seed (twice, must be idempotent) ---------------------------------
    for i in (1, 2):
        r = subprocess.run([py, "-m", "app.seed"], cwd=ROOT, env=env, capture_output=True, text=True)
        check(r.returncode == 0 and "Demo Coffee Roasters" in r.stdout, f"seed run {i}", r.stderr[-500:])

    receiver = HTTPServer(("127.0.0.1", recv_port), Receiver)
    threading.Thread(target=receiver.serve_forever, daemon=True).start()

    log = open(tmp / "uvicorn.log", "w")
    server = subprocess.Popen(
        [py, "-m", "uvicorn", "app.main:app", "--port", str(app_port), "--log-level", "warning"],
        cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT,
    )
    try:
        if not check(wait_for(lambda: httpx.get(f"{base}/openapi.json").status_code == 200), "server starts"):
            return 1
        c = httpx.Client(base_url=base, headers={"Authorization": "Bearer sk_test_demo"}, timeout=10)

        # --- Seed data + docs -----------------------------------------------
        check(len(c.get("/v1/customers").json()) == 2, "seed: 2 customers")
        check(len(c.get("/v1/payments").json()) == 3, "seed: 3 payments")
        eps = c.get("/v1/webhooks/endpoints").json()
        check(len(eps) == 1 and eps[0]["url"] == env["MOCKPAY_SEED_WEBHOOK_URL"], "seed: 1 webhook endpoint")
        spec = c.get("/openapi.json").json()
        check(
            "/v1/payments" in spec["paths"] and set(spec.get("webhooks", {}))
            == {"payment.completed", "payment.failed", "refund.completed"},
            "openapi: /v1 paths + webhooks",
        )
        check(c.get("/docs").status_code == 200, "/docs loads")
        check(httpx.get(f"{base}/v1/payments").status_code == 401, "auth: missing key -> 401")

        # --- Register our receiver ------------------------------------------
        ep = c.post("/v1/webhooks/endpoints", json={"url": f"http://127.0.0.1:{recv_port}/hook"}).json()
        secret = ep["secret"]

        # --- Payments ---------------------------------------------------------
        body = {"amount_cents": 1500, "source_token": "tok_visa", "idempotency_key": "verify-1"}
        r1 = c.post("/v1/payments", json=body)
        check(r1.status_code == 201 and r1.json()["status"] == "COMPLETED", "payment tok_visa -> 201 COMPLETED")
        pay_id = r1.json()["id"]
        r2 = c.post("/v1/payments", json=body)
        check(r2.status_code == 200 and r2.json() == r1.json(), "idempotent replay -> 200 same body")
        check(c.post("/v1/payments", json={**body, "amount_cents": 1}).status_code == 409, "idempotency conflict -> 409")
        r = c.post("/v1/payments", json={**body, "source_token": "tok_decline", "idempotency_key": "verify-2"})
        check(r.json().get("failure_reason") == "card_declined", "tok_decline -> FAILED card_declined")
        r = c.post("/v1/payments", json={**body, "source_token": "tok_bogus", "idempotency_key": "verify-3"})
        check(r.status_code == 400, "unknown token -> 400")
        check(c.post("/v1/payments", json={**body, "amount_cents": 0, "idempotency_key": "v4"}).status_code == 422,
              "amount 0 -> 422")

        # --- Refunds ----------------------------------------------------------
        r = c.post(f"/v1/payments/{pay_id}/refunds", json={"amount_cents": 500, "idempotency_key": "verify-r1"})
        check(r.status_code == 201, "partial refund -> 201")
        r = c.post(f"/v1/payments/{pay_id}/refunds", json={"amount_cents": 1001, "idempotency_key": "verify-r2"})
        check(r.status_code == 400, "over-refund -> 400")

        # --- Signed deliveries to our receiver ---------------------------------
        types = [json.loads(m["body"])["type"] for m in Receiver.received]
        check(types == ["payment.completed", "payment.failed", "refund.completed"],
              "receiver got exactly 3 events, no duplicates on replay", str(types))
        sigs_ok = all(
            verify_signature(secret, m["body"], m["headers"]["x-mockpay-signature"])
            and m["headers"]["x-mockpay-event-id"] == json.loads(m["body"])["id"]
            for m in Receiver.received
        )
        check(sigs_ok and Receiver.received, "HMAC signatures + event-id headers valid")

        deliveries = c.get("/v1/webhooks/deliveries").json()
        check(len(deliveries) == 6 and all(d["succeeded"] for d in deliveries),
              "6 deliveries logged (sink + receiver), all 2xx",
              json.dumps([(d["endpoint_url"], d["response_status"], d["error"]) for d in deliveries]))

        # --- Unreachable endpoint must not break payments ----------------------
        c.post("/v1/webhooks/endpoints", json={"url": f"http://127.0.0.1:{dead_port}/down"})
        r = c.post("/v1/payments", json={**body, "idempotency_key": "verify-5"})
        check(r.status_code == 201, "payment succeeds with unreachable webhook endpoint")
        dead = [d for d in c.get("/v1/webhooks/deliveries").json() if d["endpoint_url"].endswith("/down")]
        check(len(dead) == 1 and dead[0]["error"] and dead[0]["response_status"] is None,
              "unreachable delivery logged with error")

        # --- Replay ------------------------------------------------------------
        before = len(Receiver.received)
        mine = next(d for d in deliveries if d["endpoint_url"].endswith("/hook"))
        r = c.post(f"/v1/webhooks/deliveries/{mine['id']}/replay")
        check(r.status_code == 200 and r.json()["succeeded"] and len(Receiver.received) == before + 1
              and Receiver.received[-1]["headers"]["x-mockpay-event-id"] == mine["id"], "replay re-sends same event")

        # --- Dashboard -----------------------------------------------------------
        html = httpx.get(f"{base}/dashboard").text
        check("Demo Coffee Roasters" in html and "Webhook monitor" in html, "dashboard renders")
        r = httpx.post(f"{base}/dashboard/payments",
                       data={"api_key": "sk_test_demo", "amount_cents": "321", "source_token": "tok_visa"})
        check(r.status_code == 200 and "$3.21" in r.text and "<html" not in r.text, "dashboard creates payment (HTMX partial)")
    finally:
        server.terminate()
        server.wait(timeout=10)
        receiver.shutdown()
        log.close()

    failed = [label for ok, label in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed")
    if failed:
        print(f"Server log: {tmp / 'uvicorn.log'}")
        return 1
    shutil.rmtree(tmp, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

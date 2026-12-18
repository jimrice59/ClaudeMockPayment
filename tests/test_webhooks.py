import json
import time

import httpx

from app.services.webhooks import compute_signature, sign_header, verify_signature
from tests.conftest import SINK_URL, make_payment


def secret_of(client) -> str:
    return client.get("/v1/webhooks/endpoints").json()[0]["secret"]


def parse_sig(header: str) -> tuple[int, str]:
    parts = dict(p.split("=", 1) for p in header.split(","))
    return int(parts["t"]), parts["v1"]


def test_payment_emits_signed_webhook(client, webhook_mock):
    pay = make_payment(client, amount=1234).json()
    assert webhook_mock["sink"].call_count == 1
    request = webhook_mock["sink"].calls.last.request
    raw = request.content.decode()
    body = json.loads(raw)

    assert request.headers["content-type"] == "application/json"
    assert request.headers["x-mockpay-event-type"] == "payment.completed"
    assert request.headers["x-mockpay-event-id"] == body["id"]
    assert body["id"].startswith("evt_")
    assert body["type"] == "payment.completed"
    assert body["data"]["id"] == pay["id"]
    assert body["data"]["amount_cents"] == 1234
    assert "created_at" in body

    # HMAC-SHA256 over f"{t}.{raw_body}" with the endpoint secret
    t, sig = parse_sig(request.headers["x-mockpay-signature"])
    assert abs(time.time() - t) < 60
    assert sig == compute_signature(secret_of(client), t, raw)
    assert verify_signature(secret_of(client), raw, request.headers["x-mockpay-signature"])
    assert not verify_signature("whsec_wrong", raw, request.headers["x-mockpay-signature"])
    assert not verify_signature(secret_of(client), raw + " ", request.headers["x-mockpay-signature"])

    deliveries = client.get("/v1/webhooks/deliveries").json()
    assert len(deliveries) == 1
    d = deliveries[0]
    assert d["id"] == body["id"]
    assert d["event_type"] == "payment.completed"
    assert d["response_status"] == 200
    assert d["succeeded"] is True
    assert d["payload"] == body


def test_signature_helpers_roundtrip():
    header = sign_header("whsec_test", '{"a":1}', timestamp=1_700_000_000)
    assert header.startswith("t=1700000000,v1=")
    assert verify_signature("whsec_test", '{"a":1}', header, tolerance_seconds=None)
    assert not verify_signature("whsec_test", '{"a":1}', header)  # stale timestamp
    assert not verify_signature("whsec_test", '{"a":1}', "garbage")


def test_failed_payment_emits_payment_failed(client, webhook_mock):
    make_payment(client, token="tok_insufficient")
    body = json.loads(webhook_mock["sink"].calls.last.request.content)
    assert body["type"] == "payment.failed"
    assert body["data"]["failure_reason"] == "insufficient_funds"


def test_refund_emits_refund_completed(client, webhook_mock):
    pay = make_payment(client, amount=500).json()
    ref = client.post(f"/v1/payments/{pay['id']}/refunds", json={"idempotency_key": "r"}).json()
    body = json.loads(webhook_mock["sink"].calls.last.request.content)
    assert body["type"] == "refund.completed"
    assert body["data"]["id"] == ref["id"]
    assert body["data"]["amount_cents"] == 500
    assert body["data"]["payment"]["refunded_amount_cents"] == 500


def test_connection_error_does_not_fail_payment(client, webhook_mock):
    webhook_mock["sink"].mock(side_effect=httpx.ConnectError("connection refused"))
    resp = make_payment(client)
    assert resp.status_code == 201
    assert resp.json()["status"] == "COMPLETED"
    assert client.get(f"/v1/payments/{resp.json()['id']}").status_code == 200

    d = client.get("/v1/webhooks/deliveries").json()[0]
    assert d["response_status"] is None
    assert "ConnectError" in d["error"]
    assert d["succeeded"] is False


def test_timeout_does_not_fail_refund(client, webhook_mock):
    pay = make_payment(client).json()
    webhook_mock["sink"].mock(side_effect=httpx.ReadTimeout("timed out"))
    resp = client.post(f"/v1/payments/{pay['id']}/refunds", json={"idempotency_key": "r"})
    assert resp.status_code == 201
    d = client.get("/v1/webhooks/deliveries").json()[0]
    assert d["event_type"] == "refund.completed"
    assert "ReadTimeout" in d["error"]


def test_5xx_is_recorded(client, webhook_mock):
    webhook_mock["sink"].mock(return_value=httpx.Response(503, text="down for maintenance"))
    assert make_payment(client).status_code == 201
    d = client.get("/v1/webhooks/deliveries").json()[0]
    assert d["response_status"] == 503
    assert d["response_body"] == "down for maintenance"
    assert d["error"] == "HTTP 503"
    assert d["succeeded"] is False


def test_unreachable_registered_endpoint(client, webhook_mock):
    """A real-looking URL that isn't mocked fails inside the dispatcher, not the API call."""
    client.post("/v1/webhooks/endpoints", json={"url": "http://unreachable.invalid/hook"})
    resp = make_payment(client)
    assert resp.status_code == 201
    deliveries = client.get("/v1/webhooks/deliveries").json()
    assert len(deliveries) == 2  # one per endpoint
    by_url = {d["endpoint_url"]: d for d in deliveries}
    assert by_url[SINK_URL]["succeeded"] is True
    assert by_url["http://unreachable.invalid/hook"]["error"]


def test_register_and_list_endpoints(client):
    resp = client.post("/v1/webhooks/endpoints", json={"url": "https://example.com/hooks"})
    assert resp.status_code == 201
    ep = resp.json()
    assert ep["id"].startswith("wh_") and ep["secret"].startswith("whsec_") and ep["is_active"]
    assert len(client.get("/v1/webhooks/endpoints").json()) == 2
    assert client.post("/v1/webhooks/endpoints", json={"url": "not a url"}).status_code == 422


def test_replay_delivery(client, webhook_mock):
    webhook_mock["sink"].mock(return_value=httpx.Response(500))
    make_payment(client)
    d = client.get("/v1/webhooks/deliveries").json()[0]
    assert d["succeeded"] is False

    webhook_mock["sink"].mock(return_value=httpx.Response(200, json={"received": True}))
    resp = client.post(f"/v1/webhooks/deliveries/{d['id']}/replay")
    assert resp.status_code == 200
    replayed = resp.json()
    assert replayed["id"] == d["id"]
    assert replayed["response_status"] == 200 and replayed["succeeded"] is True and replayed["error"] is None

    request = webhook_mock["sink"].calls.last.request
    assert json.loads(request.content) == d["payload"]  # same payload, same event id
    assert request.headers["x-mockpay-event-id"] == d["id"]
    assert verify_signature(secret_of(client), request.content.decode(), request.headers["x-mockpay-signature"])


def test_replay_isolation(client, other_client):
    make_payment(client)
    d = client.get("/v1/webhooks/deliveries").json()[0]
    assert other_client.post(f"/v1/webhooks/deliveries/{d['id']}/replay").status_code == 404
    assert other_client.get("/v1/webhooks/deliveries").json() == []
    assert client.post("/v1/webhooks/deliveries/evt_nope/replay").status_code == 404


def test_webhook_sink(client):
    resp = client.post(
        "/webhook-sink",
        content=b'{"id":"evt_x"}',
        headers={"Content-Type": "application/json", "X-MockPay-Event-Type": "payment.completed", "Authorization": ""},
    )
    assert resp.status_code == 200
    assert resp.json() == {"received": True}


def test_openapi_documents_outbound_webhooks(client):
    spec = client.get("/openapi.json").json()
    hooks = spec["webhooks"]
    assert set(hooks) == {"payment.completed", "payment.failed", "refund.completed"}
    for name, op in hooks.items():
        post = op["post"]
        headers = {p["name"] for p in post["parameters"] if p["in"] == "header"}
        assert headers == {"X-MockPay-Event-Id", "X-MockPay-Event-Type", "X-MockPay-Signature"}
        assert "HMAC_SHA256" in post["description"]
        ref = post["requestBody"]["content"]["application/json"]["schema"]["$ref"]
        assert ref.endswith("RefundEvent" if name.startswith("refund") else "PaymentEvent")
    # webhooks are documentation only, never served as routes
    assert client.post("/payment.completed", json={}).status_code == 404


def test_refund_payload_matches_documented_schema(client, webhook_mock):
    from app.schemas import PaymentEvent, RefundEvent

    pay = make_payment(client).json()
    PaymentEvent.model_validate_json(webhook_mock["sink"].calls.last.request.content)
    client.post(f"/v1/payments/{pay['id']}/refunds", json={"idempotency_key": "r"})
    RefundEvent.model_validate_json(webhook_mock["sink"].calls.last.request.content)


def test_openapi_export_script(tmp_path, capsys):
    from app.openapi_export import main

    out = tmp_path / "openapi.json"
    assert main(["--check", "-o", str(out)]) == 1  # missing
    assert main(["-o", str(out)]) == 0
    assert json.loads(out.read_text())["info"]["title"] == "MockPay API"
    assert main(["--check", "-o", str(out)]) == 0
    out.write_text("{}")
    assert main(["--check", "-o", str(out)]) == 1  # stale

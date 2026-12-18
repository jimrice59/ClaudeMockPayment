import pytest

from tests.conftest import make_payment


def test_seed_creates_demo_data(client):
    customers = client.get("/v1/customers").json()
    payments = client.get("/v1/payments").json()
    endpoints = client.get("/v1/webhooks/endpoints").json()
    assert len(customers) == 2
    assert len(payments) == 3
    assert sorted(p["status"] for p in payments) == ["COMPLETED", "COMPLETED", "FAILED"]
    assert len(endpoints) == 1 and endpoints[0]["secret"].startswith("whsec_")


def test_seed_is_idempotent(db, demo_merchant):
    from app.seed import seed

    seed(db)
    seed(db)
    from sqlalchemy import func, select

    from app.models import Customer, Merchant, Payment, WebhookEndpoint

    for model, expected in [(Merchant, 1), (Customer, 2), (Payment, 3), (WebhookEndpoint, 1)]:
        assert db.scalar(select(func.count()).select_from(model)) == expected


def test_requires_auth(client):
    assert client.get("/v1/payments", headers={"Authorization": ""}).status_code == 401
    assert client.get("/v1/payments", headers={"Authorization": "Bearer sk_test_nope"}).status_code == 401


def test_create_customer(client):
    resp = client.post("/v1/customers", json={"email": "linus@example.com", "name": "Linus"})
    assert resp.status_code == 201
    assert resp.json()["id"].startswith("cust_")
    assert client.post("/v1/customers", json={"email": "not-an-email", "name": "X"}).status_code == 422


def test_successful_payment(client):
    cust = client.get("/v1/customers").json()[0]
    resp = make_payment(client, amount=1250, customer_id=cust["id"])
    assert resp.status_code == 201
    body = resp.json()
    assert body["id"].startswith("pay_")
    assert body["status"] == "COMPLETED"
    assert body["amount_cents"] == 1250 and isinstance(body["amount_cents"], int)
    assert body["currency"] == "USD"
    assert body["failure_reason"] is None
    assert client.get(f"/v1/payments/{body['id']}").json() == body


@pytest.mark.parametrize(
    "token,reason", [("tok_decline", "card_declined"), ("tok_insufficient", "insufficient_funds")]
)
def test_failed_payment_tokens(client, token, reason):
    resp = make_payment(client, token=token)
    assert resp.status_code == 201
    assert resp.json()["status"] == "FAILED"
    assert resp.json()["failure_reason"] == reason


def test_unknown_token_rejected(client):
    resp = make_payment(client, token="tok_mystery")
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "invalid_source_token"


@pytest.mark.parametrize("amount", [0, -100])
def test_non_positive_amount_rejected(client, amount):
    assert make_payment(client, amount=amount).status_code == 422


def test_float_amount_rejected(client):
    assert make_payment(client, amount=10.5).status_code == 422


def test_unknown_customer_404(client):
    assert make_payment(client, customer_id="cust_nope").status_code == 404


def test_idempotent_replay_returns_original(client, webhook_mock):
    first = make_payment(client, key="idem-1")
    calls_after_first = webhook_mock["sink"].call_count
    second = make_payment(client, key="idem-1")
    assert first.status_code == 201
    assert second.status_code == 200
    assert second.json() == first.json()
    assert webhook_mock["sink"].call_count == calls_after_first  # no duplicate webhook
    assert len(client.get("/v1/payments").json()) == 4  # 3 seeded + 1


def test_idempotency_conflict_on_different_payload(client):
    assert make_payment(client, key="idem-2", amount=100).status_code == 201
    resp = make_payment(client, key="idem-2", amount=200)
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "idempotency_conflict"


def test_idempotency_scoped_per_merchant(client, other_client):
    a = make_payment(client, key="shared-key", amount=100)
    b = make_payment(other_client, key="shared-key", amount=999)
    assert a.status_code == b.status_code == 201
    assert a.json()["id"] != b.json()["id"]


def test_merchant_isolation(client, other_client):
    pay = make_payment(client).json()
    cust = client.get("/v1/customers").json()[0]
    assert other_client.get(f"/v1/payments/{pay['id']}").status_code == 404
    assert other_client.get("/v1/payments").json() == []
    assert other_client.get("/v1/customers").json() == []
    assert other_client.post(f"/v1/payments/{pay['id']}/refunds", json={"idempotency_key": "x"}).status_code == 404
    assert make_payment(other_client, customer_id=cust["id"]).status_code == 404


def test_openapi_documents_all_v1_endpoints(client):
    spec = client.get("/openapi.json").json()
    assert spec["info"]["title"] == "MockPay API"
    assert spec["info"]["version"] == "0.1.0"
    paths = spec["paths"]
    expected = {
        ("/v1/customers", "post"), ("/v1/customers", "get"),
        ("/v1/payments", "post"), ("/v1/payments", "get"),
        ("/v1/payments/{payment_id}", "get"),
        ("/v1/payments/{payment_id}/refunds", "post"),
        ("/v1/webhooks/endpoints", "post"), ("/v1/webhooks/endpoints", "get"),
        ("/v1/webhooks/deliveries", "get"),
        ("/v1/webhooks/deliveries/{delivery_id}/replay", "post"),
        ("/webhook-sink", "post"),
    }
    for path, method in expected:
        assert method in paths.get(path, {}), f"{method.upper()} {path} missing"
    assert spec["components"]["securitySchemes"]["HTTPBearer"]["scheme"] == "bearer"
    assert client.get("/docs").status_code == 200

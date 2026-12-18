from tests.conftest import make_payment


def refund(client, payment_id, key, amount=None):
    body = {"idempotency_key": key}
    if amount is not None:
        body["amount_cents"] = amount
    return client.post(f"/v1/payments/{payment_id}/refunds", json=body)


def test_partial_then_full_refund(client):
    pay = make_payment(client, amount=1000).json()
    r1 = refund(client, pay["id"], "r1", 300)
    assert r1.status_code == 201
    assert r1.json()["id"].startswith("ref_")
    assert r1.json()["amount_cents"] == 300
    assert r1.json()["status"] == "COMPLETED"

    r2 = refund(client, pay["id"], "r2")  # omit amount -> remaining balance
    assert r2.status_code == 201
    assert r2.json()["amount_cents"] == 700
    assert client.get(f"/v1/payments/{pay['id']}").json()["refunded_amount_cents"] == 1000


def test_over_refund_rejected(client):
    pay = make_payment(client, amount=1000).json()
    assert refund(client, pay["id"], "r1", 600).status_code == 201
    resp = refund(client, pay["id"], "r2", 401)
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "refund_exceeds_payment"
    assert refund(client, pay["id"], "r3", 400).status_code == 201
    assert refund(client, pay["id"], "r4").status_code == 400  # nothing left


def test_refund_failed_payment_rejected(client):
    pay = make_payment(client, token="tok_decline").json()
    resp = refund(client, pay["id"], "r1")
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "payment_not_refundable"


def test_refund_invalid_amount(client):
    pay = make_payment(client).json()
    assert refund(client, pay["id"], "r1", 0).status_code == 422
    assert refund(client, pay["id"], "r2", -5).status_code == 422


def test_refund_unknown_payment_404(client):
    assert refund(client, "pay_nope", "r1").status_code == 404


def test_refund_idempotency(client, webhook_mock):
    pay = make_payment(client, amount=1000).json()
    first = refund(client, pay["id"], "r-idem", 250)
    sink_calls = webhook_mock["sink"].call_count
    replay = refund(client, pay["id"], "r-idem", 250)
    assert first.status_code == 201 and replay.status_code == 200
    assert replay.json() == first.json()
    assert webhook_mock["sink"].call_count == sink_calls
    assert client.get(f"/v1/payments/{pay['id']}").json()["refunded_amount_cents"] == 250

    conflict = refund(client, pay["id"], "r-idem", 300)
    assert conflict.status_code == 409

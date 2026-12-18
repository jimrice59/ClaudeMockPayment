import re

import httpx

from tests.conftest import make_payment


def test_dashboard_renders_summary(client):
    html = client.get("/dashboard").text
    assert "Demo Coffee Roasters" in html
    assert 'href="/docs"' in html
    assert "sk_test_demo" in html
    assert "$23.25" in html  # seeded completed volume: 450 + 1875
    assert "Webhook monitor" in html
    assert "whsec_" in html
    assert "card_declined" in html


def test_dashboard_unknown_key(client):
    html = client.get("/dashboard", params={"api_key": "sk_test_nope"}).text
    assert "No merchant found" in html


def test_root_redirects(client):
    resp = client.get("/", follow_redirects=False)
    assert resp.status_code in (302, 307) and resp.headers["location"] == "/dashboard"


def test_dashboard_create_payment(client, webhook_mock):
    resp = client.post(
        "/dashboard/payments",
        data={"api_key": "sk_test_demo", "amount_cents": "999", "source_token": "tok_visa", "customer_id": ""},
    )
    assert resp.status_code == 200
    assert "<html" not in resp.text  # HTMX partial
    assert "COMPLETED" in resp.text and "$9.99" in resp.text
    assert len(client.get("/v1/payments").json()) == 4
    assert webhook_mock["sink"].call_count == 1


def test_dashboard_create_payment_errors(client):
    resp = client.post("/dashboard/payments", data={"api_key": "sk_test_demo", "amount_cents": "0"})
    assert "invalid_amount" in resp.text
    resp = client.post("/dashboard/payments", data={"api_key": "sk_test_bad", "amount_cents": "100"})
    assert "Invalid API key" in resp.text


def test_dashboard_refund(client):
    pay = make_payment(client, amount=1000).json()
    resp = client.post(f"/dashboard/payments/{pay['id']}/refund", data={"api_key": "sk_test_demo", "amount_cents": "400"})
    assert resp.status_code == 200
    assert "Refund ref_" in resp.text
    assert client.get(f"/v1/payments/{pay['id']}").json()["refunded_amount_cents"] == 400

    resp = client.post(f"/dashboard/payments/{pay['id']}/refund", data={"api_key": "sk_test_demo", "amount_cents": ""})
    assert client.get(f"/v1/payments/{pay['id']}").json()["refunded_amount_cents"] == 1000

    resp = client.post(f"/dashboard/payments/{pay['id']}/refund", data={"api_key": "sk_test_demo", "amount_cents": "1"})
    assert "refund_exceeds_payment" in resp.text


def test_dashboard_webhook_endpoint_and_replay(client, webhook_mock):
    resp = client.post(
        "/dashboard/webhooks/endpoints", data={"api_key": "sk_test_demo", "url": "https://example.com/h"}
    )
    assert "registered" in resp.text and "https://example.com/h" in resp.text
    webhook_mock.post("https://example.com/h").mock(return_value=httpx.Response(204))

    make_payment(client)
    html = client.get("/dashboard").text
    assert "payment.completed" in html
    event_ids = set(re.findall(r"/dashboard/deliveries/(evt_[0-9a-f]+)/replay", html))
    assert len(event_ids) == 2

    webhook_mock["sink"].mock(side_effect=httpx.ConnectError("down"))
    evt = next(iter(event_ids))
    resp = client.post(f"/dashboard/deliveries/{evt}/replay", data={"api_key": "sk_test_demo"})
    assert f"Replayed {evt}" in resp.text

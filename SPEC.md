## 1. Goal & Scope
A local-first mock payment service inspired by Square's core APIs (merchants, customers, payments, refunds, and signed webhooks) with interactive OpenAPI docs and a web dashboard for testing transactions and inspecting webhook deliveries.

### Non-Goals (Out of Scope)
- Real card processing, PCI compliance, or bank settlements
- Background retry queues (Celery/Redis) — synchronous/in-process async dispatch with delivery logs is sufficient
- Subscriptions, invoices, disputes, or SPA frontend build pipelines

## 2. Architecture & Layout
```text
app/
main.py # FastAPI app, OpenAPI metadata, lifespan DB init
db.py # SQLAlchemy engine, SessionLocal, Base
models.py # Merchant, Customer, Payment, Refund, WebhookEndpoint, WebhookDelivery
schemas.py # Pydantic v2 schemas + OpenAPI examples
auth.py # Bearer API key dependency -> current Merchant
seed.py # Idempotent CLI seed script
services/
payments.py # Payment & refund processing + idempotency
webhooks.py # Event builder, HMAC-SHA256 signer, httpx dispatcher & logger
routers/
v1.py # JSON API endpoints (/v1/...)
dashboard.py # HTML console (/dashboard) + local /webhook-sink receiver
templates/
dashboard.html # Single-page Tailwind + HTMX console
tests/
conftest.py # TestClient + fresh SQLite fixture + httpx mock
test_payments.py
test_refunds.py
test_webhooks.py
test_dashboard.py
```

## 3. Core Data Models
- **Merchant:** `id` (`merch_...`), `name`, `api_key` (`sk_test_...`), `created_at`
- **Customer:** `id` (`cust_...`), `merchant_id`, `email`, `name`, `created_at`
- **Payment:** `id` (`pay_...`), `merchant_id`, `customer_id` (nullable), `amount_cents`, `currency` (default `"USD"`), `status` (`COMPLETED` | `FAILED`), `idempotency_key`, `request_hash`, `source_token`, `failure_reason` (nullable), `created_at`
- **Refund:** `id` (`ref_...`), `payment_id`, `amount_cents`, `status` (`COMPLETED`), `idempotency_key`, `request_hash`, `created_at`
- **WebhookEndpoint:** `id` (`wh_...`), `merchant_id`, `url`, `secret` (`whsec_...`), `is_active` (bool), `created_at`
- **WebhookDelivery:** `id` (`evt_...`), `merchant_id`, `endpoint_id`, `event_type`, `payload_json`, `response_status` (nullable int), `response_body` (nullable text), `error` (nullable text), `created_at`

## 4. API Endpoints & OpenAPI Docs
Configure `FastAPI(title="MockPay API", version="0.1.0")` with `Field(..., examples=[...])` descriptions and `HTTPBearer` security so `/docs` works out of the box.

### Core Payments & Customers
- `POST /v1/customers` & `GET /v1/customers`
- `POST /v1/payments` — Create/process payment (`201` new, `200` idempotent replay).
- Tokens: `tok_visa` -> `COMPLETED`, `tok_decline` -> `FAILED` (`card_declined`), `tok_insufficient` -> `FAILED` (`insufficient_funds`), unknown `tok_*` -> `400`.
- Emits `payment.completed` or `payment.failed`.
- `GET /v1/payments` & `GET /v1/payments/{payment_id}`
- `POST /v1/payments/{payment_id}/refunds` — Full or partial refund (`201` new, `200` replay).
- Rejects `400` if payment != `COMPLETED` or `sum(refunds) + amount_cents > payment.amount_cents`.
- Emits `refund.completed`.

### Webhooks
- `POST /v1/webhooks/endpoints` — Register target `url` (generates `whsec_...` signing secret) (`201`).
- `GET /v1/webhooks/endpoints` — List merchant's configured webhook endpoints (`200`).
- `GET /v1/webhooks/deliveries` — List recent webhook delivery attempts & HTTP status codes (`200`).
- `POST /v1/webhooks/deliveries/{delivery_id}/replay` — Re-send a recorded event payload (`200`).
- `POST /webhook-sink` — Built-in unauthenticated local receiver that logs incoming headers/body and returns `200 {"received": true}` for easy local testing.

### Webhook Payload & Signing Format
- Headers:
- `Content-Type: application/json`
- `X-MockPay-Event-Id: evt_...`
- `X-MockPay-Event-Type: payment.completed`
- `X-MockPay-Signature: t=<unix_ts>,v1=<hex_hmac_sha256>` computed over `f"{t}.{raw_json_body}"` using `endpoint.secret`.
- Body: `{"id": "evt_...", "type": "payment.completed", "created_at": "...", "data": { ... }}`

## 5. Simple Dashboard (`/dashboard`)
- Uses `sk_test_demo` by default (with an optional API key input) + header link to `/docs`.
- **Summary bar:** Completed volume ($), payment count, failed count, refunded ($).
- **Quick Test Form (HTMX):** Create a mock payment (`amount_cents`, `customer_id`, `source_token`) and trigger refunds inline.
- **Transactions table:** ID, customer, USD amount, status badge, failure reason, refunded total, and "Refund" action.
- **Webhook Monitor panel:** Configure target URL (pre-fillable with `http://127.0.0`), view `whsec_...`, inspect recent delivery logs (event type, HTTP status badge, expandable JSON payload), and click **Replay** on any delivery.

## 6. Edge Cases & Invariants
- Reject `amount_cents <= 0` (`422`/`400`).
- **Idempotency:** Scope `(merchant_id, idempotency_key)` uniquely. Identical payload replays original status/body without firing duplicate webhooks; different payload returns `409 Conflict`.
- **Webhook resilience:** Outbound `httpx` POST uses a 3-second timeout; connection errors or `5xx` responses record `error`/`response_status` in `WebhookDelivery` and **never** roll back or fail the parent payment/refund API call.
- **Merchant isolation:** All queries filter by `merchant_id`; cross-merchant access returns `404`.

## 7. Acceptance Criteria (Done Bar)
- [ ] `python -m app.seed` creates `Demo Coffee Roasters` (`sk_test_demo`), 2 customers, 3 sample payments, and 1 default webhook endpoint pointing to `http://127.0.0`.
- [ ] `/docs` loads cleanly, supports Bearer auth, and documents all `/v1/*` endpoints.
- [ ] Creating a payment or refund delivers a signed JSON payload, logs a `WebhookDelivery`, and survives unreachable webhook URLs gracefully.
- [ ] `/dashboard` lets you create payments, refund them, and inspect/replay webhook deliveries.
- [ ] `pytest -v` passes all tests (payments, refunds, idempotency, HMAC signature verification, failed webhook resilience, dashboard).


# MockPay design

MockPay is a local-first mock payment service, loosely modeled on Square. It gives
developers a realistic payments API to build against: merchants, customers, payments,
full and partial refunds, idempotency keys, and HMAC-signed webhooks. No real money or card
data is involved; outcomes are driven by test tokens.

This document explains how the application is structured and how its main flows work.
For running it, see the [README](../README.md); for the original requirements, see
[SPEC.md](../SPEC.md).

## Contents

1. [Goals and non-goals](#1-goals-and-non-goals)
2. [System context](#2-system-context)
3. [Code structure](#3-code-structure)
4. [Data model](#4-data-model)
5. [Authentication and tenancy](#5-authentication-and-tenancy)
6. [Payments](#6-payments)
7. [Refunds](#7-refunds)
8. [Idempotency](#8-idempotency)
9. [Webhooks](#9-webhooks)
10. [Dashboard](#10-dashboard)
11. [Errors](#11-errors)
12. [API reference and OpenAPI](#12-api-reference-and-openapi)
13. [Deployment](#13-deployment)
14. [Testing and verification](#14-testing-and-verification)
15. [Design decisions and limitations](#15-design-decisions-and-limitations)

## 1. Goals and non-goals

**Goals**

- A payments API that behaves like a real one in the ways integrators care about:
  deterministic outcomes, idempotent retries, refund limits, signed webhooks, and webhook
  failures that never break the payment.
- Zero setup for local use: SQLite, one `uvicorn` process, no Node build step.
- Self-documenting: OpenAPI at `/docs`, including the outbound webhook payloads.
- A dashboard to create payments, issue refunds, and inspect or replay webhook deliveries
  without writing code.

**Non-goals**

- Real card processing, PCI scope, settlement, payouts, currencies other than as a label,
  or a merchant sign-up flow.
- Automatic webhook retries with backoff. Deliveries are attempted once and can be replayed
  by hand.

## 2. System context

```mermaid
flowchart LR
    dev["Developer's app or curl"]
    browser["Browser"]
    subgraph mockpay["MockPay process"]
        api["/v1 REST API"]
        dash["/dashboard (HTMX)"]
        sink["/webhook-sink"]
        docs["/docs, /openapi.json"]
        health["/healthz"]
    end
    db[("SQLite or Postgres")]
    hook["Merchant webhook endpoint"]

    dev -- "Bearer sk_test_..." --> api
    browser --> dash
    browser --> docs
    api --> db
    dash --> db
    mockpay -- "signed POST" --> hook
    mockpay -. "signed POST (seeded default)" .-> sink
```

| Actor | Talks to | Purpose |
|---|---|---|
| Developer's app | `/v1/*` | Create customers, payments, refunds; manage webhook endpoints |
| Browser | `/dashboard`, `/docs` | Manual testing and API exploration |
| Merchant webhook endpoint | receives POSTs | Gets `payment.*` and `refund.completed` events |
| `/webhook-sink` | receives POSTs | Built-in receiver so webhooks work out of the box |
| Orchestrator | `/healthz` | Docker and Kubernetes health probes |

## 3. Code structure

The code is layered: routers parse input and shape output, services hold all business
rules, and models map to tables. Routers never touch business rules directly.

```mermaid
flowchart TD
    subgraph routers["app/routers (HTTP layer)"]
        v1["v1.py: JSON API"]
        dashboard["dashboard.py: HTML + /webhook-sink"]
        events["webhook_events.py: OpenAPI webhooks docs"]
    end
    main["app/main.py: FastAPI app, error handler, /healthz"]
    auth["app/auth.py: API key -> Merchant"]
    subgraph services["app/services (business logic)"]
        payments["payments.py: customers, payments, refunds, summary"]
        webhooks["webhooks.py: sign, dispatch, log, replay"]
        errors["errors.py: ServiceError"]
    end
    schemas["app/schemas.py: Pydantic request/response models"]
    models["app/models.py: SQLAlchemy tables"]
    db["app/db.py: engine, sessions, UTC datetimes, advisory locks"]
    seed["app/seed.py: idempotent demo data"]
    export["app/openapi_export.py: mockpay-openapi CLI"]

    main --> v1
    main --> dashboard
    main --> events
    v1 --> auth
    v1 --> payments
    v1 --> webhooks
    dashboard --> payments
    dashboard --> webhooks
    payments --> webhooks
    payments --> models
    webhooks --> models
    v1 --> schemas
    payments --> errors
    webhooks --> errors
    models --> db
    seed --> payments
    export --> main
```

| Module | Responsibility |
|---|---|
| `app/main.py` | Builds the FastAPI app, maps `ServiceError` to JSON, runs `init_db` on startup, serves `/healthz` |
| `app/routers/v1.py` | `/v1` endpoints. Each one authenticates, calls one service function, returns a schema. Sets status 200 instead of 201 on an idempotent replay |
| `app/routers/dashboard.py` | Server-rendered dashboard and its HTMX actions, plus the `/webhook-sink` receiver |
| `app/routers/webhook_events.py` | Registers the outbound events under OpenAPI 3.1 `webhooks`, so they appear in `/docs` |
| `app/services/payments.py` | Token outcomes, payment and refund rules, idempotency, dashboard summary |
| `app/services/webhooks.py` | Event payloads, HMAC signing and verification, async delivery, delivery log, replay |
| `app/db.py` | Engine for SQLite or Postgres, session factory, `UTCDateTime` type, Postgres advisory locks |
| `app/seed.py` | Demo merchant `sk_test_demo`, 2 customers, 3 payments, 1 webhook endpoint. Safe to run repeatedly |

## 4. Data model

All money is stored as integer cents (`amount_cents`), never floats. IDs are opaque strings
with a type prefix (`merch_`, `cust_`, `pay_`, `ref_`, `wh_`, `evt_`) followed by 24 random
hex characters. Timestamps are stored in UTC.

```mermaid
erDiagram
    MERCHANT ||--o{ CUSTOMER : has
    MERCHANT ||--o{ PAYMENT : owns
    MERCHANT ||--o{ REFUND : owns
    MERCHANT ||--o{ WEBHOOK_ENDPOINT : registers
    MERCHANT ||--o{ WEBHOOK_DELIVERY : owns
    CUSTOMER |o--o{ PAYMENT : "optionally pays"
    PAYMENT ||--o{ REFUND : "refunded by"
    WEBHOOK_ENDPOINT ||--o{ WEBHOOK_DELIVERY : receives

    MERCHANT {
        string id PK "merch_..."
        string name
        string api_key UK "sk_test_..."
        datetime created_at
    }
    CUSTOMER {
        string id PK "cust_..."
        string merchant_id FK
        string email
        string name
        datetime created_at
    }
    PAYMENT {
        string id PK "pay_..."
        string merchant_id FK
        string customer_id FK "nullable"
        int amount_cents
        string currency "3 letters, default USD"
        string status "COMPLETED or FAILED"
        string source_token
        string failure_reason "nullable"
        string idempotency_key "unique per merchant"
        string request_hash
        datetime created_at
    }
    REFUND {
        string id PK "ref_..."
        string merchant_id FK
        string payment_id FK
        int amount_cents
        string status "COMPLETED"
        string idempotency_key "unique per merchant"
        string request_hash
        datetime created_at
    }
    WEBHOOK_ENDPOINT {
        string id PK "wh_..."
        string merchant_id FK
        string url
        string secret "whsec_..."
        bool is_active
        datetime created_at
    }
    WEBHOOK_DELIVERY {
        string id PK "evt_... (event id)"
        string merchant_id FK
        string endpoint_id FK
        string event_type
        text payload_json
        int response_status "nullable"
        text response_body "nullable"
        text error "nullable"
        datetime created_at
    }
```

Notes:

- `Payment.refunded_amount_cents` and `refundable_amount_cents` are computed from the
  payment's refunds, not stored, so they can't drift out of sync.
- `Refund` carries its own `merchant_id` so its idempotency key can be unique per merchant
  with a plain database constraint.
- A `WebhookDelivery` row is one event sent to one endpoint. Its id is the event id that
  receivers see, so replaying it re-sends the same event.

## 5. Authentication and tenancy

Every `/v1` request needs `Authorization: Bearer <api_key>`. `app/auth.py` looks the key up
in `merchants.api_key` and injects the `Merchant` into the handler. A missing or unknown key
returns 401 with a `WWW-Authenticate: Bearer` header.

Every service query filters by `merchant_id`. A merchant asking for another merchant's
payment, customer, or webhook delivery gets 404, not 403, so the API never confirms that
another tenant's object exists.

The dashboard takes the API key as a form field (default `sk_test_demo`) and resolves it the
same way. `/webhook-sink`, `/docs`, `/openapi.json` and `/healthz` are unauthenticated.

## 6. Payments

### Outcomes

There is no card network. The `source_token` decides the outcome:

| `source_token` | `status` | `failure_reason` | Webhook event |
|---|---|---|---|
| `tok_visa` | `COMPLETED` | none | `payment.completed` |
| `tok_decline` | `FAILED` | `card_declined` | `payment.failed` |
| `tok_insufficient` | `FAILED` | `insufficient_funds` | `payment.failed` |
| anything else | not created | 400 `invalid_source_token` | none |

A declined payment is still created (201), exactly like a real processor: the request
succeeded, the charge did not.

### Lifecycle

`status` never changes after creation. Refund state is derived from refunds.

```mermaid
stateDiagram-v2
    [*] --> COMPLETED: tok_visa
    [*] --> FAILED: tok_decline / tok_insufficient
    FAILED --> [*]: not refundable
    state COMPLETED {
        [*] --> Unrefunded
        Unrefunded --> PartiallyRefunded: partial refund
        Unrefunded --> FullyRefunded: full refund
        PartiallyRefunded --> PartiallyRefunded: another partial refund
        PartiallyRefunded --> FullyRefunded: refund the remainder
    }
```

### Create-payment flow

```mermaid
sequenceDiagram
    autonumber
    participant C as Client
    participant R as v1 router
    participant A as auth
    participant P as payments service
    participant D as Database
    participant W as webhooks service
    participant E as Webhook endpoint(s)

    C->>R: POST /v1/payments (Bearer key, body)
    R->>A: resolve API key
    A-->>R: Merchant (or 401)
    R->>P: create_payment(merchant, req)
    P->>P: request_hash = sha256(canonical body minus key)
    P->>D: find payment by (merchant, idempotency_key)
    alt key already used, same hash
        D-->>P: existing payment
        P-->>R: (payment, created=False)
        R-->>C: 200 existing payment (no new webhook)
    else key already used, different hash
        P-->>R: ServiceError 409 idempotency_conflict
        R-->>C: 409
    else new key
        P->>P: validate token, customer belongs to merchant
        P->>D: INSERT payment, COMMIT
        P->>W: emit_event(payment.completed / payment.failed)
        W->>D: INSERT one delivery per active endpoint, COMMIT
        par each endpoint, 3s timeout
            W->>E: POST signed JSON
            E-->>W: status or error
        end
        W->>D: record outcomes, COMMIT
        P-->>R: (payment, created=True)
        R-->>C: 201 payment
    end
```

Webhooks are sent before the response returns, so by the time a client sees 201, the
delivery log already shows the outcome. This keeps behavior deterministic for tests and
the dashboard, at the cost of up to 3 seconds of latency when an endpoint is slow.

## 7. Refunds

`POST /v1/payments/{id}/refunds` refunds all or part of a payment.

```mermaid
flowchart TD
    start(["POST /v1/payments/{id}/refunds"]) --> idem{"Idempotency key<br/>seen before?"}
    idem -- "yes, same request" --> replay["200: return existing refund"]
    idem -- "yes, different request" --> conflict["409 idempotency_conflict"]
    idem -- no --> find{"Payment exists<br/>for this merchant?"}
    find -- no --> nf["404 not_found"]
    find -- yes --> status{"status = COMPLETED?"}
    status -- no --> nr["400 payment_not_refundable"]
    status -- yes --> amt["amount = request amount<br/>or remaining balance if omitted"]
    amt --> check{"0 < amount <= remaining?"}
    check -- no --> ex["400 refund_exceeds_payment"]
    check -- yes --> save["INSERT refund, COMMIT"]
    save --> hook["emit refund.completed"]
    hook --> ok["201 refund"]
```

- `remaining = amount_cents - sum(refunds.amount_cents)`.
- Omitting `amount_cents` refunds whatever is left, which makes "full refund" one call even
  after earlier partial refunds.
- The `refund.completed` event contains the refund and the updated parent payment, so a
  receiver can see the new `refunded_amount_cents` without a follow-up API call.

## 8. Idempotency

Both `POST /v1/payments` and `POST /v1/payments/{id}/refunds` require an `idempotency_key`.
Keys are scoped per merchant: two merchants can use the same key independently.

| Situation | Result |
|---|---|
| New key | Process the request, return 201 |
| Same key, same request | Return the original object with 200. No new webhook |
| Same key, different request | 409 `idempotency_conflict`. Nothing changes |

"Same request" is decided by `request_hash`: a SHA-256 of the request serialized as
canonical JSON (sorted keys, no whitespace), excluding the key itself. For refunds, the hash
covers the payment id and amount.

Two layers guard against duplicates:

1. **Lookup first.** The service checks for an existing row before doing any work.
2. **Database constraint.** `UNIQUE (merchant_id, idempotency_key)` catches two concurrent
   requests that both pass the lookup. The loser gets an `IntegrityError`, rolls back,
   re-reads the winner's row, and returns it as a replay (or 409 if the bodies differ).

## 9. Webhooks

### Events

| Event | Sent when | `data` |
|---|---|---|
| `payment.completed` | a payment is created with `tok_visa` | the payment |
| `payment.failed` | a payment is created with a declining token | the payment, with `failure_reason` |
| `refund.completed` | a refund is created | the refund plus its updated `payment` |

Envelope:

```json
{"id": "evt_...", "type": "payment.completed", "created_at": "2026-12-18T04:21:34.160306+00:00", "data": {...}}
```

Each POST carries these headers:

| Header | Value |
|---|---|
| `Content-Type` | `application/json` |
| `X-MockPay-Event-Id` | the event id (same as `id` in the body) |
| `X-MockPay-Event-Type` | the event type |
| `X-MockPay-Signature` | `t=<unix seconds>,v1=<hex HMAC-SHA256>` |

### Dispatch

`emit_event` creates one delivery row per **active** endpoint of the merchant, commits them
(so the attempt is recorded even if the process dies mid-send), sends them all concurrently
with `httpx.AsyncClient` and a 3-second timeout, then commits the outcomes.

Failures never propagate. A timeout, connection refusal, DNS error or non-2xx response is
written to the delivery's `error` column (for example `HTTP 503` or
`ConnectError: ...`) and the payment or refund still succeeds. Any unexpected exception in
`emit_event` itself is logged and swallowed for the same reason.

### Signing and verification

```mermaid
sequenceDiagram
    participant M as MockPay
    participant R as Receiver

    Note over M: body = compact JSON payload<br/>t = current unix time
    M->>M: v1 = HMAC_SHA256(endpoint.secret, f"{t}.{body}")
    M->>R: POST body + X-MockPay-Signature: t=...,v1=...
    Note over R: Look up the whsec_ secret for this endpoint
    R->>R: expected = HMAC_SHA256(secret, f"{t}.{raw body}")
    R->>R: constant-time compare expected vs v1
    R->>R: reject if abs(now - t) > 300s (replay protection)
    R-->>M: 2xx to acknowledge
```

The timestamp is part of the signed string, so an attacker can't reuse an old signature
with a new timestamp. Receivers must verify against the **raw** request body, before any
JSON parsing. `app.services.webhooks.verify_signature(secret, body, header)` is a
ready-made receiver-side helper, and the README shows the same check standalone.

### Replay

`POST /v1/webhooks/deliveries/{evt_id}/replay` (or the dashboard's Replay button) re-sends
the stored payload to the same endpoint. The event id and body stay the same, so receivers
can de-duplicate on `X-MockPay-Event-Id`; the signature is regenerated with a fresh
timestamp. The existing delivery row is updated in place with the new outcome.

### Built-in sink

`POST /webhook-sink` is an unauthenticated receiver that accepts anything, logs it, and keeps
the last 25 deliveries in memory for the dashboard's inbox. The seed points the demo
merchant's endpoint at `http://127.0.0.1:8000/webhook-sink`, so webhooks are visible
end to end with no extra setup. Override it with `MOCKPAY_SEED_WEBHOOK_URL`.

## 10. Dashboard

The dashboard is server-rendered Jinja2 with HTMX for interactivity and the Tailwind CDN for
styling, so there is no JavaScript build. One template, `dashboard.html`, renders either the
full page or just the `#console` fragment.

```mermaid
sequenceDiagram
    participant B as Browser (HTMX)
    participant D as dashboard router
    participant S as services
    participant DB as Database

    B->>D: GET /dashboard
    D->>DB: summary, payments, endpoints, deliveries
    D-->>B: full page
    B->>D: POST /dashboard/payments (hx-include #api-key)
    D->>S: create_payment(...)
    S->>DB: insert + webhook deliveries
    alt success
        D-->>B: #console fragment + green flash
    else ServiceError
        D->>DB: rollback
        D-->>B: #console fragment + red flash "code: message"
    end
    Note over B: HTMX swaps #console in place
```

Sections: summary bar (completed volume, counts, refunded total), quick payment form,
transactions table with inline refund forms, webhook monitor (add endpoint, view secrets,
expand deliveries, Replay), and the sink inbox. Amounts are converted from cents to dollars
only here, in the `usd` Jinja filter.

## 11. Errors

Services raise `ServiceError(status_code, code, message)`. `app/main.py` maps it to:

```json
{"error": {"code": "refund_exceeds_payment", "message": "Refund of 5000 cents exceeds remaining refundable amount of 450 cents"}}
```

| Status | `code` | Cause |
|---|---|---|
| 400 | `invalid_source_token` | unknown `source_token` |
| 400 | `payment_not_refundable` | refunding a `FAILED` payment |
| 400 | `refund_exceeds_payment` | refund amount over the remaining balance |
| 401 | | missing or unknown API key |
| 404 | `not_found` | object doesn't exist or belongs to another merchant |
| 409 | `idempotency_conflict` | key reused with a different request |
| 422 | | request validation (FastAPI's standard body), e.g. `amount_cents <= 0`, bad currency |

## 12. API reference and OpenAPI

| Method | Path | Purpose |
|---|---|---|
| POST | `/v1/customers` | Create a customer |
| GET | `/v1/customers` | List customers |
| POST | `/v1/payments` | Create a payment (idempotent) |
| GET | `/v1/payments` | List payments, newest first |
| GET | `/v1/payments/{payment_id}` | Get one payment with its refunds |
| POST | `/v1/payments/{payment_id}/refunds` | Refund all or part of a payment (idempotent) |
| POST | `/v1/webhooks/endpoints` | Register a webhook endpoint; returns its secret |
| GET | `/v1/webhooks/endpoints` | List endpoints |
| GET | `/v1/webhooks/deliveries` | Delivery log, newest first |
| POST | `/v1/webhooks/deliveries/{delivery_id}/replay` | Re-send a delivery |

The OpenAPI 3.1 document at `/openapi.json` (interactive at `/docs`) also includes a
`webhooks` section describing the three outbound events, their headers and payload schemas.
The `mockpay-openapi` command writes it to `openapi.json` in the repo, and
`mockpay-openapi --check` fails when the committed copy is stale.

## 13. Deployment

The same image and code run in three configurations. Only the database changes.

```mermaid
flowchart LR
    subgraph local["Local dev"]
        u1["uvicorn --reload"] --> s1[("./data/payments.db")]
    end
    subgraph compose["Docker Compose"]
        c1["mockpay container<br/>seed, then uvicorn"] --> s2[("SQLite in volume<br/>mockpay-data")]
    end
    subgraph k8s["Kubernetes (namespace mockpay)"]
        svc["Service mockpay :80"] --> p1["pod 1"]
        svc --> p2["pod 2"]
        svc --> p3["pod 3"]
        p1 --> pg[("Postgres StatefulSet<br/>1Gi PVC")]
        p2 --> pg
        p3 --> pg
    end
```

| | Local | Docker Compose | Kubernetes |
|---|---|---|---|
| Database | SQLite file | SQLite in a named volume | Postgres 17 StatefulSet |
| Replicas | 1 | 1 | 3 (Deployment) |
| Seeding | `python -m app.seed` | on every container start | `seed` initContainer in every pod |
| Health | none | Docker `HEALTHCHECK` on `/healthz` | readiness `/healthz`, liveness `/openapi.json` |
| Config | defaults | defaults | `MOCKPAY_DATABASE_URL` built from a Secret |

### Kubernetes startup

SQLite can't be shared safely across pods, so Kubernetes uses Postgres. With three pods
starting at once, table creation and seeding would race, so both run under Postgres
advisory locks (`pg_advisory_lock`). On SQLite the locks do nothing.

```mermaid
sequenceDiagram
    participant P1 as Pod 1 seed
    participant P2 as Pod 2 seed
    participant PG as Postgres

    P1->>PG: wait until SELECT 1 succeeds
    P2->>PG: wait until SELECT 1 succeeds
    P1->>PG: pg_advisory_lock(SCHEMA)
    P2->>PG: pg_advisory_lock(SCHEMA) blocks
    P1->>PG: CREATE TABLE IF NOT EXISTS ...
    P1->>PG: unlock SCHEMA
    PG-->>P2: lock granted
    P2->>PG: tables exist, nothing to do, unlock
    P1->>PG: pg_advisory_lock(SEED)
    P2->>PG: pg_advisory_lock(SEED) blocks
    P1->>PG: insert demo merchant, customers, payments
    P1->>PG: unlock SEED
    PG-->>P2: lock granted
    P2->>PG: everything already seeded, unlock
    Note over P1,P2: initContainers exit, uvicorn starts,<br/>readiness on /healthz admits traffic
```

Probe choice: readiness uses `/healthz`, which returns 503 when the database is
unreachable, so a pod stops receiving traffic during an outage. Liveness deliberately uses
`/openapi.json`, which doesn't touch the database, so a database outage doesn't make
Kubernetes restart every pod at once. A PodDisruptionBudget keeps at least 2 of the 3 pods
up during node maintenance.

## 14. Testing and verification

| Layer | What it covers | How to run |
|---|---|---|
| pytest (`tests/`) | Auth, tenancy, payments, tokens, validation, idempotency, refunds, signatures, webhook failure handling, replay, dashboard, OpenAPI, health | `pytest -v` |
| OpenAPI check | committed `openapi.json` matches the code | `mockpay-openapi --check` |
| Smoke test | real uvicorn process, temp DB, real HTTP, local receiver that verifies HMAC signatures | `.claude/skills/verify/smoke.py` |
| Docker check | image builds, container is healthy and non-root, seeded, payment and webhook work | `.claude/skills/verify/docker_check.py` |

Tests run against an in-memory SQLite database per test and never make real network calls:
an autouse `respx` fixture mocks all outbound `httpx` traffic and fails any request to an
unmocked URL. The `/verify` skill runs all four layers, and a pre-commit hook runs the first
three before any commit that touches code.

## 15. Design decisions and limitations

| Decision | Why | Trade-off |
|---|---|---|
| Integer cents everywhere | No floating-point rounding errors | Display code must convert (done only in the `usd` filter) |
| Business logic only in `app/services/` | One place for rules; the API and dashboard share it | Slightly more plumbing in routers |
| Webhooks sent before the response | Deterministic: the delivery log is complete when the client gets 201 | A slow endpoint adds up to 3s per request |
| No automatic retries | Keeps the mock simple and predictable | Failed deliveries need a manual replay |
| 404 for other merchants' objects | Doesn't reveal that another tenant's object exists | Slightly less specific errors |
| Hash-based idempotency conflict detection | Catches accidental key reuse with a different body | Key reuse with an identical body is always a replay, even much later |
| Delivery id equals event id | Receivers can de-duplicate replays | One event to two endpoints produces two different event ids |
| SQLite by default, Postgres for multi-replica | Zero setup locally; correctness when scaled | Two database dialects to keep compatible |

Known limitations:

- The `/webhook-sink` inbox is in process memory: it resets on restart, and in Kubernetes
  each pod has its own.
- No database migrations: `create_all` only creates missing tables, so schema changes to
  existing tables need a reset (or adding Alembic).
- Webhook secrets are stored in plain text, which is fine for a mock but not for production.
- There is no pagination beyond fixed limits (100 payments, 50 deliveries).

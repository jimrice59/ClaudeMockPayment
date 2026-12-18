# MockPay

Local-first mock payment service (merchants, customers, payments, refunds, signed webhooks)
with OpenAPI docs at `/docs` and a dashboard at `/dashboard`. See `SPEC.md`.

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"        # or: uv sync --extra dev
python -m app.seed
uvicorn app.main:app --reload  # http://127.0.0.1:8000/dashboard
pytest -v
```

Demo API key: `sk_test_demo`.

## Docker

```bash
docker compose up --build -d   # http://localhost:8000/dashboard
docker compose logs -f
docker compose down            # add -v to also delete the database volume
```

The container seeds the database on every start (idempotent) and keeps SQLite in the
`mockpay-data` volume at `/app/data`. The seeded webhook endpoint points at the app's own
`/webhook-sink`. To deliver webhooks to a receiver on your host, register an endpoint
such as `http://host.docker.internal:9000/hooks`.

## Test tokens
| `source_token`     | Result                                  |
|--------------------|-----------------------------------------|
| `tok_visa`         | `COMPLETED`                             |
| `tok_decline`      | `FAILED` (`card_declined`)              |
| `tok_insufficient` | `FAILED` (`insufficient_funds`)         |
| anything else      | `400 invalid_source_token`              |

## Verifying webhook signatures
`X-MockPay-Signature: t=<unix_ts>,v1=<hex>` where
`hex = HMAC_SHA256(endpoint.secret, f"{t}.{raw_body}")`. See
`app.services.webhooks.verify_signature`.

## OpenAPI spec
Live at `/openapi.json` (and `/docs`, `/redoc`). The spec documents the `/v1/*` API and,
under OpenAPI 3.1 `webhooks`, the outbound `payment.completed`, `payment.failed`, and
`refund.completed` events with their signature headers and payload schemas.

Export without running the server:
```bash
mockpay-openapi                 # writes ./openapi.json (or: python -m app.openapi_export)
mockpay-openapi -o -            # stdout
mockpay-openapi --check         # exit 1 if ./openapi.json is stale (CI)
```

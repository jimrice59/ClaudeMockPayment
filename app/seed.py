"""Idempotent seed: `python -m app.seed`.

Creates Demo Coffee Roasters (sk_test_demo), 2 customers, 3 sample payments, and a
default webhook endpoint pointing at the local /webhook-sink. Safe to run repeatedly.
"""

import asyncio
import os

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import schemas
from app.db import SEED_LOCK, SessionLocal, advisory_lock, init_db
from app.models import Customer, Merchant, WebhookEndpoint
from app.services import payments

DEMO_API_KEY = "sk_test_demo"
DEMO_MERCHANT_NAME = "Demo Coffee Roasters"
DEFAULT_WEBHOOK_URL = os.environ.get("MOCKPAY_SEED_WEBHOOK_URL", "http://127.0.0.1:8000/webhook-sink")

CUSTOMERS = [
    ("ada@example.com", "Ada Lovelace"),
    ("grace@example.com", "Grace Hopper"),
]
# (idempotency_key, amount_cents, source_token, customer index)
PAYMENTS = [
    ("seed-payment-1", 450, "tok_visa", 0),
    ("seed-payment-2", 1875, "tok_visa", 1),
    ("seed-payment-3", 1200, "tok_decline", 0),
]


def seed(db: Session) -> Merchant:
    merchant = db.scalar(select(Merchant).where(Merchant.api_key == DEMO_API_KEY))
    if merchant is None:
        merchant = Merchant(name=DEMO_MERCHANT_NAME, api_key=DEMO_API_KEY)
        db.add(merchant)
        db.commit()

    customers = []
    for email, name in CUSTOMERS:
        cust = db.scalar(select(Customer).where(Customer.merchant_id == merchant.id, Customer.email == email))
        if cust is None:
            cust = payments.create_customer(db, merchant, schemas.CustomerCreate(email=email, name=name))
        customers.append(cust)

    for key, amount, token, cust_idx in PAYMENTS:
        req = schemas.PaymentCreate(
            amount_cents=amount, source_token=token, customer_id=customers[cust_idx].id, idempotency_key=key
        )
        # notify=False: the dev server (and its /webhook-sink) usually isn't running while seeding.
        asyncio.run(payments.create_payment(db, merchant, req, notify=False))

    if db.scalar(select(WebhookEndpoint).where(WebhookEndpoint.merchant_id == merchant.id)) is None:
        db.add(WebhookEndpoint(merchant_id=merchant.id, url=DEFAULT_WEBHOOK_URL))
        db.commit()
    return merchant


def main() -> None:
    init_db()
    # The lock lets every Kubernetes replica run the seed initContainer safely.
    with advisory_lock(SEED_LOCK), SessionLocal() as db:
        merchant = seed(db)
        print(f"Seeded merchant '{merchant.name}' ({merchant.id}) with API key {merchant.api_key}")


if __name__ == "__main__":
    main()

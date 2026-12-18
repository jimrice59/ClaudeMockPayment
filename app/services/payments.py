"""Customer, payment, and refund processing with per-merchant idempotency."""

import hashlib
import json

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app import schemas
from app.models import Customer, Merchant, Payment, Refund
from app.services import webhooks
from app.services.errors import ServiceError

# source_token -> (status, failure_reason)
TOKEN_OUTCOMES: dict[str, tuple[str, str | None]] = {
    "tok_visa": ("COMPLETED", None),
    "tok_decline": ("FAILED", "card_declined"),
    "tok_insufficient": ("FAILED", "insufficient_funds"),
}


def _request_hash(payload: dict) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _conflict(key: str) -> ServiceError:
    return ServiceError(
        409, "idempotency_conflict", f"Idempotency key '{key}' was already used with a different request"
    )


# --- Customers -------------------------------------------------------------
def create_customer(db: Session, merchant: Merchant, req: schemas.CustomerCreate) -> Customer:
    customer = Customer(merchant_id=merchant.id, email=str(req.email), name=req.name)
    db.add(customer)
    db.commit()
    return customer


def list_customers(db: Session, merchant: Merchant) -> list[Customer]:
    return list(
        db.scalars(select(Customer).where(Customer.merchant_id == merchant.id).order_by(Customer.created_at))
    )


# --- Payments --------------------------------------------------------------
def get_payment(db: Session, merchant: Merchant, payment_id: str) -> Payment:
    payment = db.scalar(
        select(Payment)
        .options(selectinload(Payment.refunds))
        .where(Payment.id == payment_id, Payment.merchant_id == merchant.id)
    )
    if payment is None:
        raise ServiceError(404, "not_found", f"Payment {payment_id} not found")
    return payment


def list_payments(db: Session, merchant: Merchant, limit: int = 100) -> list[Payment]:
    return list(
        db.scalars(
            select(Payment)
            .options(selectinload(Payment.refunds))
            .where(Payment.merchant_id == merchant.id)
            .order_by(Payment.created_at.desc())
            .limit(limit)
        )
    )


def _find_payment_by_key(db: Session, merchant: Merchant, key: str) -> Payment | None:
    return db.scalar(select(Payment).where(Payment.merchant_id == merchant.id, Payment.idempotency_key == key))


def payment_data(payment: Payment) -> dict:
    return schemas.PaymentOut.model_validate(payment).model_dump(mode="json")


async def create_payment(
    db: Session, merchant: Merchant, req: schemas.PaymentCreate, *, notify: bool = True
) -> tuple[Payment, bool]:
    """Process a payment. Returns (payment, created); created=False means idempotent replay."""
    request_hash = _request_hash(req.model_dump(mode="json", exclude={"idempotency_key"}))

    existing = _find_payment_by_key(db, merchant, req.idempotency_key)
    if existing is not None:
        if existing.request_hash != request_hash:
            raise _conflict(req.idempotency_key)
        return existing, False

    if req.source_token not in TOKEN_OUTCOMES:
        raise ServiceError(400, "invalid_source_token", f"Unknown source_token '{req.source_token}'")
    if req.customer_id is not None:
        customer = db.scalar(
            select(Customer).where(Customer.id == req.customer_id, Customer.merchant_id == merchant.id)
        )
        if customer is None:
            raise ServiceError(404, "not_found", f"Customer {req.customer_id} not found")

    status, failure_reason = TOKEN_OUTCOMES[req.source_token]
    payment = Payment(
        merchant_id=merchant.id,
        customer_id=req.customer_id,
        amount_cents=req.amount_cents,
        currency=req.currency,
        status=status,
        failure_reason=failure_reason,
        source_token=req.source_token,
        idempotency_key=req.idempotency_key,
        request_hash=request_hash,
    )
    payment.refunds = []
    db.add(payment)
    try:
        db.commit()
    except IntegrityError:  # lost a race on the same idempotency key
        db.rollback()
        existing = _find_payment_by_key(db, merchant, req.idempotency_key)
        if existing is None or existing.request_hash != request_hash:
            raise _conflict(req.idempotency_key) from None
        return existing, False

    if notify:
        event = "payment.completed" if status == "COMPLETED" else "payment.failed"
        await webhooks.emit_event(db, merchant.id, event, payment_data(payment))
    return payment, True


# --- Refunds ---------------------------------------------------------------
def _find_refund_by_key(db: Session, merchant: Merchant, key: str) -> Refund | None:
    return db.scalar(select(Refund).where(Refund.merchant_id == merchant.id, Refund.idempotency_key == key))


async def create_refund(
    db: Session, merchant: Merchant, payment_id: str, req: schemas.RefundCreate, *, notify: bool = True
) -> tuple[Refund, bool]:
    """Refund all or part of a payment. Returns (refund, created)."""
    request_hash = _request_hash({"payment_id": payment_id, "amount_cents": req.amount_cents})

    existing = _find_refund_by_key(db, merchant, req.idempotency_key)
    if existing is not None:
        if existing.request_hash != request_hash:
            raise _conflict(req.idempotency_key)
        return existing, False

    payment = get_payment(db, merchant, payment_id)
    if payment.status != "COMPLETED":
        raise ServiceError(400, "payment_not_refundable", f"Payment {payment_id} has status {payment.status}")
    remaining = payment.refundable_amount_cents
    amount = req.amount_cents if req.amount_cents is not None else remaining
    if amount <= 0 or amount > remaining:
        raise ServiceError(
            400,
            "refund_exceeds_payment",
            f"Refund of {amount} cents exceeds remaining refundable amount of {remaining} cents",
        )

    refund = Refund(
        merchant_id=merchant.id,
        payment=payment,
        amount_cents=amount,
        status="COMPLETED",
        idempotency_key=req.idempotency_key,
        request_hash=request_hash,
    )
    db.add(refund)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = _find_refund_by_key(db, merchant, req.idempotency_key)
        if existing is None or existing.request_hash != request_hash:
            raise _conflict(req.idempotency_key) from None
        return existing, False

    if notify:
        data = schemas.RefundEventData.model_validate(refund).model_dump(mode="json")
        await webhooks.emit_event(db, merchant.id, "refund.completed", data)
    return refund, True


# --- Reporting -------------------------------------------------------------
def summary(db: Session, merchant: Merchant) -> dict[str, int]:
    def scalar(stmt) -> int:
        return int(db.scalar(stmt) or 0)

    by_merchant = Payment.merchant_id == merchant.id
    return {
        "completed_volume_cents": scalar(
            select(func.sum(Payment.amount_cents)).where(by_merchant, Payment.status == "COMPLETED")
        ),
        "payment_count": scalar(select(func.count()).select_from(Payment).where(by_merchant)),
        "failed_count": scalar(
            select(func.count()).select_from(Payment).where(by_merchant, Payment.status == "FAILED")
        ),
        "refunded_cents": scalar(
            select(func.sum(Refund.amount_cents)).where(Refund.merchant_id == merchant.id)
        ),
    }

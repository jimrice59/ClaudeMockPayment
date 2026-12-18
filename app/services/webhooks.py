"""Webhook event building, HMAC-SHA256 signing, async httpx dispatch, and delivery logging.

Dispatch failures are always recorded on the WebhookDelivery row and never raised, so a
broken webhook endpoint can never fail or roll back the payment/refund that triggered it.
"""

import asyncio
import hashlib
import hmac
import json
import logging
import time

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import utcnow
from app.models import Merchant, WebhookDelivery, WebhookEndpoint, new_id
from app.services.errors import ServiceError

log = logging.getLogger("mockpay.webhooks")

TIMEOUT_SECONDS = 3.0
MAX_STORED_BODY = 2000
SIGNATURE_HEADER = "X-MockPay-Signature"


# --- Signing ---------------------------------------------------------------
def compute_signature(secret: str, timestamp: int, body: str) -> str:
    return hmac.new(secret.encode(), f"{timestamp}.{body}".encode(), hashlib.sha256).hexdigest()


def sign_header(secret: str, body: str, timestamp: int | None = None) -> str:
    t = int(time.time()) if timestamp is None else timestamp
    return f"t={t},v1={compute_signature(secret, t, body)}"


def verify_signature(secret: str, body: str, header: str, tolerance_seconds: int | None = 300) -> bool:
    """Receiver-side helper: validate an `X-MockPay-Signature` header."""
    try:
        parts = dict(p.split("=", 1) for p in header.split(","))
        t = int(parts["t"])
        sig = parts["v1"]
    except (ValueError, KeyError):
        return False
    if tolerance_seconds is not None and abs(time.time() - t) > tolerance_seconds:
        return False
    return hmac.compare_digest(compute_signature(secret, t, body), sig)


# --- Endpoints -------------------------------------------------------------
def create_endpoint(db: Session, merchant: Merchant, url: str) -> WebhookEndpoint:
    endpoint = WebhookEndpoint(merchant_id=merchant.id, url=url)
    db.add(endpoint)
    db.commit()
    return endpoint


def list_endpoints(db: Session, merchant: Merchant) -> list[WebhookEndpoint]:
    return list(
        db.scalars(
            select(WebhookEndpoint)
            .where(WebhookEndpoint.merchant_id == merchant.id)
            .order_by(WebhookEndpoint.created_at.desc())
        )
    )


def list_deliveries(db: Session, merchant: Merchant, limit: int = 50) -> list[WebhookDelivery]:
    return list(
        db.scalars(
            select(WebhookDelivery)
            .where(WebhookDelivery.merchant_id == merchant.id)
            .order_by(WebhookDelivery.created_at.desc())
            .limit(limit)
        )
    )


# --- Dispatch --------------------------------------------------------------
async def _send(delivery: WebhookDelivery, endpoint: WebhookEndpoint) -> None:
    """POST one delivery and record the outcome on the row (no commit). Never raises."""
    body = delivery.payload_json
    headers = {
        "Content-Type": "application/json",
        "X-MockPay-Event-Id": delivery.id,
        "X-MockPay-Event-Type": delivery.event_type,
        SIGNATURE_HEADER: sign_header(endpoint.secret, body),
    }
    delivery.response_status = None
    delivery.response_body = None
    delivery.error = None
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS) as client:
            resp = await client.post(endpoint.url, content=body.encode(), headers=headers)
        delivery.response_status = resp.status_code
        delivery.response_body = resp.text[:MAX_STORED_BODY]
        if not resp.is_success:
            delivery.error = f"HTTP {resp.status_code}"
    except Exception as exc:  # timeouts, connection refused, DNS, anything
        delivery.error = f"{type(exc).__name__}: {exc}"[:MAX_STORED_BODY] or type(exc).__name__
        log.warning("Webhook delivery %s to %s failed: %s", delivery.id, endpoint.url, delivery.error)


async def emit_event(db: Session, merchant_id: str, event_type: str, data: dict) -> list[WebhookDelivery]:
    """Create, sign, and send one delivery per active endpoint. Never raises."""
    try:
        endpoints = list(
            db.scalars(
                select(WebhookEndpoint).where(
                    WebhookEndpoint.merchant_id == merchant_id, WebhookEndpoint.is_active.is_(True)
                )
            )
        )
        deliveries = []
        for endpoint in endpoints:
            event_id = new_id("evt")
            created_at = utcnow()
            payload = {
                "id": event_id,
                "type": event_type,
                "created_at": created_at.isoformat(),
                "data": data,
            }
            delivery = WebhookDelivery(
                id=event_id,
                merchant_id=merchant_id,
                endpoint_id=endpoint.id,
                event_type=event_type,
                payload_json=json.dumps(payload, separators=(",", ":")),
                created_at=created_at,
            )
            delivery.endpoint = endpoint
            db.add(delivery)
            deliveries.append(delivery)
        db.commit()  # persist the attempt before sending

        await asyncio.gather(*(_send(d, d.endpoint) for d in deliveries))
        db.commit()
        return deliveries
    except Exception:
        log.exception("Failed to emit %s webhooks", event_type)
        db.rollback()
        return []


async def replay_delivery(db: Session, merchant: Merchant, delivery_id: str) -> WebhookDelivery:
    """Re-send the recorded payload (same event id, fresh signature) and update the log row."""
    delivery = db.scalar(
        select(WebhookDelivery).where(
            WebhookDelivery.id == delivery_id, WebhookDelivery.merchant_id == merchant.id
        )
    )
    if delivery is None:
        raise ServiceError(404, "not_found", f"Webhook delivery {delivery_id} not found")
    await _send(delivery, delivery.endpoint)
    db.commit()
    return delivery

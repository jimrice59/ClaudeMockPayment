"""HTML console (/dashboard) and the local /webhook-sink receiver."""

import json
import logging
from collections import deque
from datetime import UTC, datetime
from pathlib import Path

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app import schemas
from app.auth import merchant_by_api_key
from app.db import get_db
from app.models import Merchant, new_id
from app.services import payments, webhooks
from app.services.errors import ServiceError

log = logging.getLogger("mockpay.sink")
router = APIRouter()
templates = Jinja2Templates(directory=Path(__file__).resolve().parent.parent / "templates")
templates.env.filters["usd"] = lambda cents: f"${(cents or 0) / 100:,.2f}"
templates.env.filters["pretty_json"] = lambda obj: json.dumps(obj, indent=2)

DEFAULT_API_KEY = "sk_test_demo"
SINK_LOG: deque[dict] = deque(maxlen=25)


def _render(
    request: Request,
    db: Session,
    api_key: str,
    *,
    partial: bool,
    flash: str | None = None,
    flash_error: bool = False,
) -> HTMLResponse:
    merchant = merchant_by_api_key(db, api_key)
    ctx: dict = {
        "partial": partial,
        "api_key": api_key,
        "merchant": merchant,
        "flash": flash,
        "flash_error": flash_error,
        "sink_log": list(SINK_LOG),
        "default_sink_url": str(request.base_url).rstrip("/") + "/webhook-sink",
    }
    if merchant is not None:
        ctx |= {
            "summary": payments.summary(db, merchant),
            "payments": payments.list_payments(db, merchant, limit=50),
            "customers": payments.list_customers(db, merchant),
            "endpoints": webhooks.list_endpoints(db, merchant),
            "deliveries": webhooks.list_deliveries(db, merchant, limit=25),
        }
    return templates.TemplateResponse(request, "dashboard.html", ctx)


async def _action(request: Request, db: Session, api_key: str, fn) -> HTMLResponse:
    merchant = merchant_by_api_key(db, api_key)
    if merchant is None:
        return _render(request, db, api_key, partial=True, flash="Invalid API key", flash_error=True)
    try:
        msg = await fn(merchant)
        return _render(request, db, api_key, partial=True, flash=msg)
    except ServiceError as exc:
        db.rollback()
        return _render(request, db, api_key, partial=True, flash=f"{exc.code}: {exc.message}", flash_error=True)


@router.get("/dashboard", response_class=HTMLResponse, include_in_schema=False)
def dashboard(request: Request, api_key: str = DEFAULT_API_KEY, db: Session = Depends(get_db)):
    return _render(request, db, api_key or DEFAULT_API_KEY, partial=False)


@router.get("/dashboard/console", response_class=HTMLResponse, include_in_schema=False)
def dashboard_console(request: Request, api_key: str = DEFAULT_API_KEY, db: Session = Depends(get_db)):
    return _render(request, db, api_key, partial=True)


@router.post("/dashboard/payments", response_class=HTMLResponse, include_in_schema=False)
async def dashboard_create_payment(
    request: Request,
    api_key: str = Form(DEFAULT_API_KEY),
    amount_cents: int = Form(...),
    source_token: str = Form("tok_visa"),
    customer_id: str = Form(""),
    db: Session = Depends(get_db),
):
    async def run(merchant: Merchant) -> str:
        if amount_cents <= 0:
            raise ServiceError(400, "invalid_amount", "amount_cents must be greater than 0")
        req = schemas.PaymentCreate(
            amount_cents=amount_cents,
            source_token=source_token,
            customer_id=customer_id or None,
            idempotency_key=new_id("dash"),
        )
        payment, _ = await payments.create_payment(db, merchant, req)
        return f"Payment {payment.id} {payment.status}" + (
            f" ({payment.failure_reason})" if payment.failure_reason else ""
        )

    return await _action(request, db, api_key, run)


@router.post("/dashboard/payments/{payment_id}/refund", response_class=HTMLResponse, include_in_schema=False)
async def dashboard_refund(
    request: Request,
    payment_id: str,
    api_key: str = Form(DEFAULT_API_KEY),
    amount_cents: str = Form(""),
    db: Session = Depends(get_db),
):
    async def run(merchant: Merchant) -> str:
        try:
            amount = int(amount_cents) if amount_cents.strip() else None
        except ValueError:
            raise ServiceError(400, "invalid_amount", "amount_cents must be an integer") from None
        if amount is not None and amount <= 0:
            raise ServiceError(400, "invalid_amount", "amount_cents must be greater than 0")
        req = schemas.RefundCreate(amount_cents=amount, idempotency_key=new_id("dash"))
        refund, _ = await payments.create_refund(db, merchant, payment_id, req)
        return f"Refund {refund.id} of {refund.amount_cents / 100:,.2f} created"

    return await _action(request, db, api_key, run)


@router.post("/dashboard/webhooks/endpoints", response_class=HTMLResponse, include_in_schema=False)
async def dashboard_create_endpoint(
    request: Request, api_key: str = Form(DEFAULT_API_KEY), url: str = Form(...), db: Session = Depends(get_db)
):
    async def run(merchant: Merchant) -> str:
        try:
            parsed = schemas.WebhookEndpointCreate(url=url)
        except ValueError:
            raise ServiceError(400, "invalid_url", f"Invalid URL: {url}") from None
        endpoint = webhooks.create_endpoint(db, merchant, str(parsed.url))
        return f"Webhook endpoint {endpoint.id} registered"

    return await _action(request, db, api_key, run)


@router.post("/dashboard/deliveries/{delivery_id}/replay", response_class=HTMLResponse, include_in_schema=False)
async def dashboard_replay(
    request: Request, delivery_id: str, api_key: str = Form(DEFAULT_API_KEY), db: Session = Depends(get_db)
):
    async def run(merchant: Merchant) -> str:
        d = await webhooks.replay_delivery(db, merchant, delivery_id)
        outcome = d.error or f"HTTP {d.response_status}"
        return f"Replayed {d.id}: {outcome}"

    return await _action(request, db, api_key, run)


@router.post("/webhook-sink", tags=["Testing"], summary="Local webhook receiver (unauthenticated)")
async def webhook_sink(request: Request) -> dict:
    raw = (await request.body()).decode(errors="replace")
    headers = {k: v for k, v in request.headers.items() if k.lower().startswith("x-mockpay") or k.lower() == "content-type"}
    log.info("webhook-sink received %s: %s", headers.get("x-mockpay-event-type"), raw)
    SINK_LOG.appendleft({"received_at": datetime.now(UTC).isoformat(timespec="seconds"), "headers": headers, "body": raw})
    return {"received": True}

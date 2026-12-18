"""JSON API endpoints (/v1/...). Thin handlers; logic lives in app.services."""

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.orm import Session

from app import schemas
from app.auth import get_current_merchant
from app.db import get_db
from app.models import Merchant
from app.services import payments, webhooks

ERRORS = {
    400: {"model": schemas.ErrorOut, "description": "Invalid request"},
    401: {"description": "Invalid or missing API key"},
    404: {"model": schemas.ErrorOut, "description": "Not found (or belongs to another merchant)"},
}

router = APIRouter(prefix="/v1", responses={401: ERRORS[401]})


# --- Customers -------------------------------------------------------------
@router.post("/customers", response_model=schemas.CustomerOut, status_code=201, tags=["Customers"])
def create_customer(
    body: schemas.CustomerCreate,
    merchant: Merchant = Depends(get_current_merchant),
    db: Session = Depends(get_db),
):
    return payments.create_customer(db, merchant, body)


@router.get("/customers", response_model=list[schemas.CustomerOut], tags=["Customers"])
def list_customers(merchant: Merchant = Depends(get_current_merchant), db: Session = Depends(get_db)):
    return payments.list_customers(db, merchant)


# --- Payments --------------------------------------------------------------
@router.post(
    "/payments",
    response_model=schemas.PaymentOut,
    status_code=201,
    tags=["Payments"],
    summary="Create (process) a payment",
    responses={
        200: {"model": schemas.PaymentOut, "description": "Idempotent replay of an earlier request"},
        400: ERRORS[400],
        404: ERRORS[404],
        409: {"model": schemas.ErrorOut, "description": "Idempotency key reused with a different payload"},
    },
)
async def create_payment(
    body: schemas.PaymentCreate,
    response: Response,
    merchant: Merchant = Depends(get_current_merchant),
    db: Session = Depends(get_db),
):
    payment, created = await payments.create_payment(db, merchant, body)
    if not created:
        response.status_code = status.HTTP_200_OK
    return payment


@router.get("/payments", response_model=list[schemas.PaymentOut], tags=["Payments"])
def list_payments(
    limit: int = Query(100, ge=1, le=500),
    merchant: Merchant = Depends(get_current_merchant),
    db: Session = Depends(get_db),
):
    return payments.list_payments(db, merchant, limit)


@router.get(
    "/payments/{payment_id}", response_model=schemas.PaymentOut, tags=["Payments"], responses={404: ERRORS[404]}
)
def get_payment(payment_id: str, merchant: Merchant = Depends(get_current_merchant), db: Session = Depends(get_db)):
    return payments.get_payment(db, merchant, payment_id)


@router.post(
    "/payments/{payment_id}/refunds",
    response_model=schemas.RefundOut,
    status_code=201,
    tags=["Refunds"],
    summary="Refund a payment (full or partial)",
    responses={
        200: {"model": schemas.RefundOut, "description": "Idempotent replay of an earlier request"},
        400: ERRORS[400],
        404: ERRORS[404],
        409: {"model": schemas.ErrorOut, "description": "Idempotency key reused with a different payload"},
    },
)
async def create_refund(
    payment_id: str,
    body: schemas.RefundCreate,
    response: Response,
    merchant: Merchant = Depends(get_current_merchant),
    db: Session = Depends(get_db),
):
    refund, created = await payments.create_refund(db, merchant, payment_id, body)
    if not created:
        response.status_code = status.HTTP_200_OK
    return refund


# --- Webhooks --------------------------------------------------------------
@router.post("/webhooks/endpoints", response_model=schemas.WebhookEndpointOut, status_code=201, tags=["Webhooks"])
def create_webhook_endpoint(
    body: schemas.WebhookEndpointCreate,
    merchant: Merchant = Depends(get_current_merchant),
    db: Session = Depends(get_db),
):
    return webhooks.create_endpoint(db, merchant, str(body.url))


@router.get("/webhooks/endpoints", response_model=list[schemas.WebhookEndpointOut], tags=["Webhooks"])
def list_webhook_endpoints(merchant: Merchant = Depends(get_current_merchant), db: Session = Depends(get_db)):
    return webhooks.list_endpoints(db, merchant)


@router.get("/webhooks/deliveries", response_model=list[schemas.WebhookDeliveryOut], tags=["Webhooks"])
def list_webhook_deliveries(
    limit: int = Query(50, ge=1, le=500),
    merchant: Merchant = Depends(get_current_merchant),
    db: Session = Depends(get_db),
):
    return webhooks.list_deliveries(db, merchant, limit)


@router.post(
    "/webhooks/deliveries/{delivery_id}/replay",
    response_model=schemas.WebhookDeliveryOut,
    tags=["Webhooks"],
    responses={404: ERRORS[404]},
)
async def replay_webhook_delivery(
    delivery_id: str, merchant: Merchant = Depends(get_current_merchant), db: Session = Depends(get_db)
):
    return await webhooks.replay_delivery(db, merchant, delivery_id)

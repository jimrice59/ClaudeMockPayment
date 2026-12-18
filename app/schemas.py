"""Pydantic v2 request/response schemas with OpenAPI examples."""

from datetime import datetime
from typing import Any, Literal

from pydantic import AnyHttpUrl, BaseModel, ConfigDict, EmailStr, Field


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# --- Customers -------------------------------------------------------------
class CustomerCreate(BaseModel):
    email: EmailStr = Field(..., examples=["ada@example.com"])
    name: str = Field(..., min_length=1, max_length=200, examples=["Ada Lovelace"])


class CustomerOut(ORMModel):
    id: str = Field(..., examples=["cust_3f9a0c1b2d4e5f6a7b8c9d0e"])
    merchant_id: str
    email: str
    name: str
    created_at: datetime


# --- Payments --------------------------------------------------------------
class PaymentCreate(BaseModel):
    amount_cents: int = Field(..., gt=0, description="Amount in integer cents.", examples=[1250])
    currency: str = Field("USD", pattern=r"^[A-Z]{3}$", examples=["USD"])
    source_token: str = Field(
        ...,
        description="Test token: `tok_visa` (success), `tok_decline`, `tok_insufficient`.",
        examples=["tok_visa"],
    )
    customer_id: str | None = Field(None, examples=["cust_3f9a0c1b2d4e5f6a7b8c9d0e"])
    idempotency_key: str = Field(
        ...,
        min_length=1,
        max_length=255,
        description="Unique per merchant. Replaying the same key + payload returns the original payment.",
        examples=["order-1001"],
    )


class PaymentOut(ORMModel):
    id: str = Field(..., examples=["pay_9b1c2d3e4f5a6b7c8d9e0f1a"])
    merchant_id: str
    customer_id: str | None
    amount_cents: int = Field(..., examples=[1250])
    currency: str = Field(..., examples=["USD"])
    status: Literal["COMPLETED", "FAILED"]
    source_token: str
    failure_reason: str | None = Field(None, examples=[None, "card_declined"])
    idempotency_key: str
    refunded_amount_cents: int = Field(..., examples=[0])
    created_at: datetime


# --- Refunds ---------------------------------------------------------------
class RefundCreate(BaseModel):
    amount_cents: int | None = Field(
        None, gt=0, description="Omit for a full refund of the remaining balance.", examples=[500]
    )
    idempotency_key: str = Field(..., min_length=1, max_length=255, examples=["refund-1001-a"])


class RefundOut(ORMModel):
    id: str = Field(..., examples=["ref_0a1b2c3d4e5f6a7b8c9d0e1f"])
    payment_id: str
    amount_cents: int
    status: Literal["COMPLETED"]
    idempotency_key: str
    created_at: datetime


# --- Webhooks --------------------------------------------------------------
class WebhookEndpointCreate(BaseModel):
    url: AnyHttpUrl = Field(..., examples=["http://127.0.0.1:8000/webhook-sink"])


class WebhookEndpointOut(ORMModel):
    id: str = Field(..., examples=["wh_1a2b3c4d5e6f7a8b9c0d1e2f"])
    url: str
    secret: str = Field(..., examples=["whsec_..."])
    is_active: bool
    created_at: datetime


class WebhookDeliveryOut(ORMModel):
    id: str = Field(..., examples=["evt_1a2b3c4d5e6f7a8b9c0d1e2f"])
    endpoint_id: str
    endpoint_url: str | None
    event_type: str = Field(..., examples=["payment.completed"])
    payload: dict[str, Any]
    response_status: int | None = Field(None, examples=[200])
    response_body: str | None
    error: str | None
    succeeded: bool
    created_at: datetime


class ErrorOut(BaseModel):
    error: dict[str, str] = Field(..., examples=[{"code": "card_declined", "message": "..."}])


# --- Outbound webhook event payloads (documented under OpenAPI `webhooks`) ---
class RefundEventData(RefundOut):
    payment: PaymentOut = Field(..., description="The refunded payment, after this refund was applied.")


class PaymentEvent(BaseModel):
    id: str = Field(..., description="Event id; same as `X-MockPay-Event-Id`.", examples=["evt_1a2b3c4d5e6f7a8b9c0d1e2f"])
    type: Literal["payment.completed", "payment.failed"]
    created_at: datetime
    data: PaymentOut


class RefundEvent(BaseModel):
    id: str = Field(..., description="Event id; same as `X-MockPay-Event-Id`.", examples=["evt_1a2b3c4d5e6f7a8b9c0d1e2f"])
    type: Literal["refund.completed"]
    created_at: datetime
    data: RefundEventData

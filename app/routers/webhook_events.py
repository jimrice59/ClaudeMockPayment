"""OpenAPI 3.1 `webhooks` documentation for the events MockPay sends to merchant endpoints.

These operations are never served; they only describe outbound requests so the
exported spec (`mockpay-openapi`) covers both directions of the integration.
"""

from fastapi import FastAPI, Header

from app import schemas

SIGNING_DOC = (
    "Sent as `POST <endpoint.url>` with `Content-Type: application/json`. "
    "Verify `X-MockPay-Signature: t=<unix_ts>,v1=<hex>` where "
    "`hex = HMAC_SHA256(endpoint.secret, f\"{t}.{raw_body}\")`, comparing in constant time "
    "against the **raw** request body. Respond with any 2xx within 3 seconds; other responses "
    "and timeouts are logged as failed deliveries (see `GET /v1/webhooks/deliveries`) and can "
    "be re-sent with `POST /v1/webhooks/deliveries/{delivery_id}/replay`, which reuses the "
    "same event id."
)

RECEIVER_RESPONSES = {200: {"description": "Any 2xx acknowledges the delivery."}}


def register(app: FastAPI) -> None:
    hooks = app.webhooks

    @hooks.post("payment.completed", tags=["Webhooks"], summary="A payment succeeded",
                description=SIGNING_DOC, responses=RECEIVER_RESPONSES)
    def payment_completed(
        body: schemas.PaymentEvent,
        x_mockpay_event_id: str = Header(..., alias="X-MockPay-Event-Id"),
        x_mockpay_event_type: str = Header(..., alias="X-MockPay-Event-Type", examples=["payment.completed"]),
        x_mockpay_signature: str = Header(..., alias="X-MockPay-Signature", examples=["t=1765000000,v1=5f2b...e9a1"]),
    ) -> None: ...

    @hooks.post("payment.failed", tags=["Webhooks"], summary="A payment was declined",
                description=SIGNING_DOC, responses=RECEIVER_RESPONSES)
    def payment_failed(
        body: schemas.PaymentEvent,
        x_mockpay_event_id: str = Header(..., alias="X-MockPay-Event-Id"),
        x_mockpay_event_type: str = Header(..., alias="X-MockPay-Event-Type", examples=["payment.failed"]),
        x_mockpay_signature: str = Header(..., alias="X-MockPay-Signature", examples=["t=1765000000,v1=5f2b...e9a1"]),
    ) -> None: ...

    @hooks.post("refund.completed", tags=["Webhooks"], summary="A refund was issued",
                description=SIGNING_DOC, responses=RECEIVER_RESPONSES)
    def refund_completed(
        body: schemas.RefundEvent,
        x_mockpay_event_id: str = Header(..., alias="X-MockPay-Event-Id"),
        x_mockpay_event_type: str = Header(..., alias="X-MockPay-Event-Type", examples=["refund.completed"]),
        x_mockpay_signature: str = Header(..., alias="X-MockPay-Signature", examples=["t=1765000000,v1=5f2b...e9a1"]),
    ) -> None: ...

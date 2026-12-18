"""FastAPI application: OpenAPI metadata, lifespan DB init, routers."""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse

from app.db import init_db, ping_db
from app.routers import dashboard, v1, webhook_events
from app.services.errors import ServiceError

logging.basicConfig(level=logging.INFO)


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield


app = FastAPI(
    title="MockPay API",
    version="0.1.0",
    description=(
        "Local-first mock payment service inspired by Square. Authenticate with "
        "`Authorization: Bearer sk_test_demo`. All amounts are integer cents.\n\n"
        "Test tokens: `tok_visa` (COMPLETED), `tok_decline` (FAILED: card_declined), "
        "`tok_insufficient` (FAILED: insufficient_funds)."
    ),
    lifespan=lifespan,
    openapi_tags=[
        {"name": "Customers"},
        {"name": "Payments"},
        {"name": "Refunds"},
        {"name": "Webhooks", "description": "Signed with HMAC-SHA256 in `X-MockPay-Signature: t=..,v1=..`."},
        {"name": "Testing"},
    ],
)


@app.exception_handler(ServiceError)
async def service_error_handler(request: Request, exc: ServiceError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content={"error": {"code": exc.code, "message": exc.message}})


@app.get("/", include_in_schema=False)
def root():
    return RedirectResponse("/dashboard")


@app.get("/healthz", include_in_schema=False)
def healthz():
    """Liveness/readiness probe: 200 when the database answers."""
    try:
        ping_db()
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={"status": "unavailable", "error": type(exc).__name__})
    return {"status": "ok"}


app.include_router(v1.router)
app.include_router(dashboard.router)
webhook_events.register(app)

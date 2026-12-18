"""Bearer API key authentication -> current Merchant."""

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Merchant

bearer = HTTPBearer(auto_error=False, description="Merchant API key, e.g. `sk_test_demo`.")


def merchant_by_api_key(db: Session, api_key: str | None) -> Merchant | None:
    if not api_key:
        return None
    return db.scalar(select(Merchant).where(Merchant.api_key == api_key))


def get_current_merchant(
    creds: HTTPAuthorizationCredentials | None = Depends(bearer),
    db: Session = Depends(get_db),
) -> Merchant:
    merchant = merchant_by_api_key(db, creds.credentials if creds else None)
    if merchant is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing API key",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return merchant

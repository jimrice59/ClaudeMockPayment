"""SQLAlchemy engine, session factory, and declarative Base."""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import DateTime, create_engine, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool
from sqlalchemy.types import TypeDecorator

DEFAULT_DATABASE_URL = "sqlite:///./data/payments.db"
DATABASE_URL = os.environ.get("MOCKPAY_DATABASE_URL", DEFAULT_DATABASE_URL)

# Postgres advisory-lock keys, so replicas starting together don't race.
SCHEMA_LOCK = 0x4D4F434B01  # create_all
SEED_LOCK = 0x4D4F434B02  # app.seed


def make_engine(url: str):
    """SQLite (default) or Postgres, e.g. `postgresql+psycopg://user:pw@host/db`."""
    if not url.startswith("sqlite"):
        return create_engine(url, pool_pre_ping=True)
    kwargs: dict = {"connect_args": {"check_same_thread": False}}
    if url in ("sqlite://", "sqlite:///:memory:"):
        kwargs["poolclass"] = StaticPool
    elif url.startswith("sqlite:///"):
        Path(url.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)
    return create_engine(url, **kwargs)


engine = make_engine(DATABASE_URL)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


class UTCDateTime(TypeDecorator):
    """Stores UTC datetimes; SQLite drops tzinfo, so re-attach it on load."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is not None and value.tzinfo is not None:
            value = value.astimezone(UTC).replace(tzinfo=None)
        return value

    def process_result_value(self, value, dialect):
        return value.replace(tzinfo=UTC) if value is not None else None


def utcnow() -> datetime:
    return datetime.now(UTC)


@contextmanager
def advisory_lock(key: int, bind=None) -> Iterator[None]:
    """Serialize a block across processes on Postgres; a no-op on SQLite."""
    bind = bind or engine
    if bind.dialect.name != "postgresql":
        yield
        return
    with bind.connect() as conn:
        conn.execute(text("SELECT pg_advisory_lock(:k)"), {"k": key})
        conn.commit()
        try:
            yield
        finally:
            conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": key})
            conn.commit()


def init_db(bind=None) -> None:
    from app import models  # noqa: F401  (register tables)

    bind = bind or engine
    with advisory_lock(SCHEMA_LOCK, bind):
        Base.metadata.create_all(bind=bind)


def ping_db() -> None:
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

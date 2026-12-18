import os

# Point the app's default engine at an in-memory DB before importing it, so the
# lifespan's init_db() never touches ./data/payments.db during tests.
os.environ["MOCKPAY_DATABASE_URL"] = "sqlite://"

import httpx  # noqa: E402
import pytest  # noqa: E402
import respx  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app.db import get_db, init_db, make_engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Merchant  # noqa: E402
from app.seed import DEFAULT_WEBHOOK_URL, seed  # noqa: E402

SINK_URL = DEFAULT_WEBHOOK_URL


@pytest.fixture
def session_factory():
    engine = make_engine("sqlite://")
    init_db(engine)
    yield sessionmaker(bind=engine, expire_on_commit=False)
    engine.dispose()


@pytest.fixture
def db(session_factory):
    with session_factory() as session:
        yield session


@pytest.fixture(autouse=True)
def webhook_mock():
    """Intercept every outbound httpx call; tests never hit the network.

    Unmatched URLs raise inside the dispatcher (and are recorded as delivery errors).
    """
    with respx.mock(assert_all_called=False, assert_all_mocked=True) as mock:
        mock.post(SINK_URL, name="sink").mock(return_value=httpx.Response(200, json={"received": True}))
        yield mock


@pytest.fixture
def demo_merchant(db) -> Merchant:
    return seed(db)


@pytest.fixture
def client(session_factory, demo_merchant):
    def override_get_db():
        with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as c:
        c.headers["Authorization"] = "Bearer sk_test_demo"
        yield c
    app.dependency_overrides.clear()


@pytest.fixture
def other_client(client, db):
    """A second merchant, for isolation tests (shares the same app + DB)."""
    db.add(Merchant(name="Other Shop", api_key="sk_test_other"))
    db.commit()
    with TestClient(app) as c:
        c.headers["Authorization"] = "Bearer sk_test_other"
        yield c


def make_payment(client, key="order-1", amount=1000, token="tok_visa", **extra):
    return client.post(
        "/v1/payments",
        json={"amount_cents": amount, "source_token": token, "idempotency_key": key, **extra},
    )

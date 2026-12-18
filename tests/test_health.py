"""Health probe used by Docker and Kubernetes, and DB helpers for multi-replica startup."""

import app.main
from app.db import SCHEMA_LOCK, advisory_lock, make_engine


def test_healthz_ok(client):
    r = client.get("/healthz")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_healthz_reports_db_failure(client, monkeypatch):
    def boom():
        raise ConnectionError("db down")

    monkeypatch.setattr(app.main, "ping_db", boom)
    r = client.get("/healthz")
    assert r.status_code == 503
    assert r.json() == {"status": "unavailable", "error": "ConnectionError"}


def test_healthz_not_in_openapi(client):
    assert "/healthz" not in client.get("/openapi.json").json()["paths"]


def test_advisory_lock_is_noop_on_sqlite():
    with advisory_lock(SCHEMA_LOCK, make_engine("sqlite://")):
        pass


def test_postgres_engine_has_no_sqlite_connect_args():
    eng = make_engine("postgresql+psycopg://u:p@localhost/db")
    assert eng.dialect.name == "postgresql"
    assert eng.pool._pre_ping

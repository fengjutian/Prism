"""Kubernetes liveness/readiness probes and the migration-skip switch."""

from __future__ import annotations

from app.core.config import settings


def test_livez_and_readyz(client):
    assert client.get("/livez").status_code == 200
    response = client.get("/readyz")
    assert response.status_code == 200, response.text
    assert response.json()["checks"]["database"] is True
    assert response.json()["checks"]["schema"] is True


def test_readyz_returns_503_when_database_is_unreachable(client, monkeypatch):
    class BrokenSession:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, *args, **kwargs):
            raise RuntimeError("database down")

    monkeypatch.setattr("app.main.SessionLocal", lambda: BrokenSession())
    response = client.get("/readyz")
    assert response.status_code == 503
    assert response.json()["checks"]["database"] is False


def test_readyz_returns_503_when_schema_is_outdated(client, monkeypatch):
    monkeypatch.setattr("app.main.schema_is_current", lambda: False)
    response = client.get("/readyz")
    assert response.status_code == 503
    assert response.json()["checks"] == {"database": True, "schema": False}


def test_skip_migrations_defaults_to_false():
    assert settings.skip_migrations is False

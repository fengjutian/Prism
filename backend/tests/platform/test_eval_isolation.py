from pathlib import Path
from runpy import run_path
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine, select, text

from alembic.migration import MigrationContext
from alembic.operations import Operations
from app.db.session import SessionLocal
from app.evals import _worker
from app.evals.__main__ import main
from app.evals.runner import load_suite, run_suite
from app.models.entities import Agent, ApiKey

ROOT = Path(__file__).resolve().parents[2]


def test_migrate_legacy_agents():
    migration = run_path(str(ROOT / "alembic/versions/b421d7139ace_agent_source.py"))
    with create_engine("sqlite://").begin() as db, Operations.context(MigrationContext.configure(db)):
        db.execute(text("CREATE TABLE agents (id INTEGER PRIMARY KEY, name TEXT)"))
        names = ["eval:tools:first", "Eval:manual:x", "eval:manual", "eval::x", "normal"]
        db.execute(text("INSERT INTO agents(name) VALUES (:name)"), [{"name": name} for name in names])
        migration["upgrade"]()
        assert db.scalars(text("SELECT source FROM agents ORDER BY id")).all() == ["eval"] + ["standard"] * 4
        migration["downgrade"]()
        assert db.scalars(text("SELECT name FROM agents ORDER BY id")).all() == names


def test_cli_does_not_touch_existing_database(tmp_path, monkeypatch):
    existing = tmp_path / "existing.db"
    existing.write_bytes(b"untouched")
    monkeypatch.setenv("DATABASE_URL", "sqlite:///" + existing.as_posix())
    assert main(["--suite", str(ROOT / "evals/baseline.json"), "--quiet"]) == 0
    assert existing.read_bytes() == b"untouched"
    with SessionLocal() as db:
        assert not db.scalars(select(Agent).where(Agent.source == "eval")).first()


def test_exception_revokes_only_worker_key(monkeypatch):
    monkeypatch.setattr(_worker, "TestClient", MagicMock())
    with SessionLocal() as db:
        before = set(db.scalars(select(ApiKey.id)))

    def fail(*args):
        with SessionLocal() as db:
            assert len(set(db.scalars(select(ApiKey.id))) - before) == 1
        raise RuntimeError("suite interrupted")

    monkeypatch.setattr(_worker, "run_suite", fail)
    with pytest.raises(RuntimeError, match="suite interrupted"):
        _worker.main(["--suite", str(ROOT / "evals/baseline.json")])
    with SessionLocal() as db:
        assert set(db.scalars(select(ApiKey.id))) == before


def test_cleanup_completed_tool_cases(client):
    report = run_suite(client, load_suite(ROOT / "evals/tools.json"))
    assert not report.failed
    rows = client.get("/api/v1/agents?eval_only=true").json()["items"]
    assert len(rows) == len(report.results)
    for row in rows:
        assert client.delete(f"/api/v1/agents/{row['id']}?eval_only=true").status_code == 204
    assert client.get("/api/v1/agents?eval_only=true").json()["total"] == 0

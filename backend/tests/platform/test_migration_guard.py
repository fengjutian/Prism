"""Multi-replica migration guard uses database-level named locks."""

from __future__ import annotations

from sqlalchemy.engine import make_url

from app.db import migrate


class _FakeConnection:
    def __init__(self, statements: list[str]):
        self.statements = statements

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, statement, params=None):
        self.statements.append(str(statement))


class _FakeEngine:
    def __init__(self, statements: list[str]):
        self.statements = statements
        self.disposed = False

    def connect(self):
        return _FakeConnection(self.statements)

    def dispose(self):
        self.disposed = True


def test_sqlite_guard_does_not_connect(monkeypatch):
    def fail(*args, **kwargs):
        raise AssertionError("sqlite must not open a lock connection")

    monkeypatch.setattr(migrate, "create_engine", fail)
    with migrate._migration_guard(make_url("sqlite:///tmp.db")):
        pass


def test_postgres_guard_acquires_and_releases_named_lock(monkeypatch):
    statements: list[str] = []
    engine = _FakeEngine(statements)
    monkeypatch.setattr(migrate, "create_engine", lambda url: engine)

    with migrate._migration_guard(make_url("postgresql://user:pw@localhost/db")):
        pass

    assert statements == [
        "SELECT pg_advisory_lock(:key)",
        "SELECT pg_advisory_unlock(:key)",
    ]
    assert engine.disposed is True


def test_mysql_guard_acquires_and_releases_named_lock(monkeypatch):
    statements: list[str] = []
    engine = _FakeEngine(statements)
    monkeypatch.setattr(migrate, "create_engine", lambda url: engine)

    with migrate._migration_guard(make_url("mysql+pymysql://user:pw@localhost/db")):
        pass

    assert statements == [
        "SELECT GET_LOCK(:name, :timeout)",
        "SELECT RELEASE_LOCK(:name)",
    ]
    assert engine.disposed is True

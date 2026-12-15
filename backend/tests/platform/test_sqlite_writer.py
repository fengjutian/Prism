from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

from app.core.security import hash_session_token
from app.core.tenancy import DEFAULT_TENANT
from app.db import sqlite_writer
from app.db.session import SessionLocal
from app.models.entities import PasswordSession, User


def test_touch_password_session_is_throttled() -> None:
    now = datetime.now(UTC)
    with SessionLocal() as db:
        user = User(
            subject="local:writer-test",
            display_name="Writer Test",
            auth_source="local",
            tenant_id=DEFAULT_TENANT,
        )
        db.add(user)
        db.flush()
        session = PasswordSession(
            user_id=user.id,
            token_hash=hash_session_token("sess_writer_test"),
            expires_at=now + timedelta(hours=1),
            last_used_at=now - timedelta(minutes=10),
            tenant_id=DEFAULT_TENANT,
        )
        db.add(session)
        db.commit()
        session_id = session.id

    assert sqlite_writer.touch_password_session_last_used(session_id, now) is True
    assert sqlite_writer.touch_password_session_last_used(session_id, now + timedelta(seconds=1)) is False

    with SessionLocal() as db:
        refreshed = db.get(PasswordSession, session_id)
        assert refreshed is not None
        assert refreshed.last_used_at == now.replace(tzinfo=None)


def test_writer_can_restart_across_application_lifespans() -> None:
    sqlite_writer.start_sqlite_writer()
    asyncio.run(sqlite_writer.stop_sqlite_writer())
    sqlite_writer.start_sqlite_writer()
    asyncio.run(sqlite_writer.stop_sqlite_writer())


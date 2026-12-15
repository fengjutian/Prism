"""Process-local serialized writes for the desktop SQLite database.

Only non-critical, high-contention writes belong here. Strong-consistency operations continue to use their request
session directly. PostgreSQL and MySQL bypass this module entirely.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session
from sqlite_write_queue import SqliteWriteQueue, WriteQueueError

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.entities import PasswordSession

logger = logging.getLogger(__name__)

_LAST_USED_INTERVAL = timedelta(minutes=5)
_writer_lock = threading.Lock()
_writer: SqliteWriteQueue[Session] | None = None


def start_sqlite_writer() -> None:
    """Start one writer for this process when the configured database is SQLite."""

    if not settings.is_sqlite:
        return
    global _writer
    with _writer_lock:
        if _writer is None:
            _writer = SqliteWriteQueue(
                SessionLocal,
                max_queue_size=256,
                result_timeout=2.0,
                thread_name="oaos-sqlite-writer",
            )
            _writer.start()


async def stop_sqlite_writer() -> None:
    """Detach and drain the writer without blocking the event loop."""

    global _writer
    with _writer_lock:
        writer, _writer = _writer, None
    if writer is not None:
        await asyncio.to_thread(writer.close)


def touch_password_session_last_used(session_id: str, used_at: datetime) -> bool:
    """Persist a throttled session heartbeat without making authentication depend on it."""

    if not settings.is_sqlite:
        return False
    start_sqlite_writer()
    with _writer_lock:
        writer = _writer
    if writer is None:  # pragma: no cover - defensive: settings changed concurrently
        return False

    cutoff = used_at - _LAST_USED_INTERVAL

    def touch(db: Session) -> bool:
        password_session = db.get(
            PasswordSession,
            session_id,
            execution_options={"include_all_tenants": True},
        )
        if password_session is None:
            return False
        previous = password_session.last_used_at
        if previous is not None:
            previous = previous.replace(tzinfo=UTC) if previous.tzinfo is None else previous.astimezone(UTC)
            if previous >= cutoff:
                return False
        password_session.last_used_at = used_at
        return True

    try:
        return writer.execute(touch, enqueue_timeout=0.1)
    except WriteQueueError:
        logger.warning(
            "SQLite session heartbeat was skipped because the write queue was unavailable",
            exc_info=True,
            extra={"fields": {"password_session_id": session_id}},
        )
        return False
    except Exception:
        # last_used_at is telemetry, not an authentication decision. A valid token must remain usable if this
        # best-effort write fails after all transient-lock retries.
        logger.warning(
            "SQLite session heartbeat failed",
            exc_info=True,
            extra={"fields": {"password_session_id": session_id}},
        )
        return False


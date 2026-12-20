"""Database-backed leader leases for global background loops."""

from __future__ import annotations

import asyncio
import os
import socket
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from app.db.session import SessionLocal
from app.models.base import now_utc
from app.models.entities import LeaderLease

PLATFORM_TENANT = "__platform__"


def _as_utc(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _holder() -> str:
    return f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4()}"


def _acquire(name: str, holder: str, ttl_seconds: float) -> bool:
    now = now_utc()
    with SessionLocal() as db:
        row = db.scalar(
            select(LeaderLease)
            .where(LeaderLease.name == name, LeaderLease.tenant_id == PLATFORM_TENANT)
            .execution_options(include_all_tenants=True)
        )
        if row is None:
            db.add(
                LeaderLease(
                    tenant_id=PLATFORM_TENANT,
                    name=name,
                    holder=holder,
                    expires_at=now + timedelta(seconds=ttl_seconds),
                )
            )
            try:
                db.commit()
                return True
            except IntegrityError:
                db.rollback()
                return False
        if _as_utc(row.expires_at) > now:
            return False
        result = db.execute(
            update(LeaderLease)
            .where(LeaderLease.id == row.id, LeaderLease.expires_at <= now)
            .values(
                holder=holder,
                expires_at=now + timedelta(seconds=ttl_seconds),
                updated_at=now,
            )
            .execution_options(synchronize_session=False)
        )
        db.commit()
        return result.rowcount == 1  # type: ignore[attr-defined]


def _renew(name: str, holder: str, ttl_seconds: float) -> bool:
    now = now_utc()
    with SessionLocal() as db:
        result = db.execute(
            update(LeaderLease)
            .where(
                LeaderLease.name == name,
                LeaderLease.tenant_id == PLATFORM_TENANT,
                LeaderLease.holder == holder,
            )
            .values(expires_at=now + timedelta(seconds=ttl_seconds), updated_at=now)
            .execution_options(synchronize_session=False)
        )
        db.commit()
        return result.rowcount == 1  # type: ignore[attr-defined]


def _release(name: str, holder: str) -> None:
    with SessionLocal() as db:
        db.execute(
            update(LeaderLease)
            .where(
                LeaderLease.name == name,
                LeaderLease.tenant_id == PLATFORM_TENANT,
                LeaderLease.holder == holder,
            )
            .values(expires_at=now_utc(), updated_at=now_utc())
            .execution_options(synchronize_session=False)
        )
        db.commit()


@asynccontextmanager
async def leader_lease(name: str, *, ttl_seconds: float = 30.0) -> AsyncIterator[bool]:
    """Yield True when this process currently owns the named lease."""
    holder = _holder()
    ttl = max(5.0, ttl_seconds)
    acquired = await asyncio.to_thread(_acquire, name, holder, ttl)
    if not acquired:
        yield False
        return
    stop = asyncio.Event()

    async def heartbeat() -> None:
        interval = max(1.0, ttl / 3)
        while True:
            try:
                await asyncio.wait_for(stop.wait(), timeout=interval)
                return
            except TimeoutError:
                if not await asyncio.to_thread(_renew, name, holder, ttl):
                    return

    task = asyncio.create_task(heartbeat())
    try:
        yield True
    finally:
        stop.set()
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        await asyncio.to_thread(_release, name, holder)

"""Leader lease primitive for single-leader background loops."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update

from app.db.session import SessionLocal
from app.models.entities import LeaderLease
from app.services.operations.leader_lease import (
    PLATFORM_TENANT,
    _acquire,
    _release,
    _renew,
    leader_lease,
)


def test_only_one_holder_and_release_allows_takeover():
    assert _acquire("test-lease", "holder-a", 30) is True
    assert _acquire("test-lease", "holder-b", 30) is False
    assert _renew("test-lease", "holder-a", 30) is True
    assert _renew("test-lease", "holder-b", 30) is False
    _release("test-lease", "holder-a")
    assert _acquire("test-lease", "holder-b", 30) is True
    _release("test-lease", "holder-b")


def test_expired_lease_can_be_taken_over():
    assert _acquire("expired-lease", "holder-a", 30) is True
    with SessionLocal() as db:
        db.execute(
            update(LeaderLease)
            .where(
                LeaderLease.name == "expired-lease",
                LeaderLease.tenant_id == PLATFORM_TENANT,
            )
            .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
        db.commit()
        row = db.scalar(
            select(LeaderLease)
            .where(LeaderLease.name == "expired-lease")
            .execution_options(include_all_tenants=True)
        )
        assert row is not None
    assert _acquire("expired-lease", "holder-b", 30) is True
    _release("expired-lease", "holder-b")


def test_async_context_manager_blocks_second_holder():
    async def scenario() -> None:
        async with leader_lease("ctx-lease", ttl_seconds=5) as first:
            assert first is True
            async with leader_lease("ctx-lease", ttl_seconds=5) as second:
                assert second is False
        async with leader_lease("ctx-lease", ttl_seconds=5) as third:
            assert third is True

    asyncio.run(scenario())

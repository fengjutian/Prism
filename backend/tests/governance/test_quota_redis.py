"""Redis 版 token 配额：准入、结算、释放、过期回收与状态读取。"""

from __future__ import annotations

from datetime import timedelta

import fakeredis
import pytest
from sqlalchemy import select

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.db.session import SessionLocal
from app.models.entities import QuotaLedger, QuotaLimit, QuotaReservation, now_utc
from app.services.usage_reporting import quota
from app.services.usage_reporting.quota import (
    QuotaScope,
    current_status,
    drain_expired_reservations,
    release,
    reserve,
    settle,
)
from app.services.usage_reporting.quota_redis import reset_quota_redis_client, set_quota_redis_client


@pytest.fixture(autouse=True)
def redis_quota(monkeypatch):
    monkeypatch.setattr(settings, "gateway_quota_backend", "redis")
    client = fakeredis.FakeRedis(decode_responses=True)
    set_quota_redis_client(client)
    yield client
    reset_quota_redis_client()


def _set_limit(*, scope_type: str = "tenant", scope_id: str = "default", limit_tokens: int = 1000) -> None:
    with SessionLocal() as db:
        db.add(
            QuotaLimit(
                scope_type=scope_type,
                scope_id=scope_id,
                window_kind="day",
                limit_tokens=limit_tokens,
            )
        )
        db.commit()


def _redis_values(client, ledger: QuotaLedger) -> dict[str, int]:
    raw = client.hgetall(quota._redis_key(ledger))
    return {field: int(raw.get(field, 0)) for field in ("consumed_tokens", "reserved_tokens", "consumed_runs")}


def _ledger() -> QuotaLedger:
    with SessionLocal() as db:
        ledger = db.scalar(select(QuotaLedger))
        assert ledger is not None
        return ledger


def test_redis_reserve_and_settle_update_shared_counters(redis_quota):
    _set_limit(limit_tokens=1000)
    scope = QuotaScope(tenant_id="default")
    with SessionLocal() as db:
        reservation = reserve(db, scope, est_tokens=100, run_id="redis-diff")
        assert reservation is not None
        db.commit()

    ledger = _ledger()
    assert _redis_values(redis_quota, ledger) == {
        "consumed_tokens": 0,
        "reserved_tokens": 100,
        "consumed_runs": 0,
    }
    with SessionLocal() as db:
        assert current_status(db, scope)["reserved_tokens"] == 100

    with SessionLocal() as db:
        settle(db, reservation, actual_tokens=40)
        db.commit()
    assert _redis_values(redis_quota, ledger) == {
        "consumed_tokens": 40,
        "reserved_tokens": 0,
        "consumed_runs": 1,
    }


def test_redis_limit_rejects_before_db_ledger_is_charged(redis_quota):
    _set_limit(limit_tokens=100)
    scope = QuotaScope(tenant_id="default")
    with SessionLocal() as db:
        assert reserve(db, scope, est_tokens=80, run_id="redis-over-1") is not None
        with pytest.raises(AppError) as excinfo:
            reserve(db, scope, est_tokens=30, run_id="redis-over-2")
        assert excinfo.value.code == ErrorCode.QUOTA_EXCEEDED
        db.commit()
    ledger = _ledger()
    values = _redis_values(redis_quota, ledger)
    assert values["reserved_tokens"] == 80
    assert values["consumed_tokens"] == 0


def test_redis_release_and_expired_reclaim(redis_quota):
    _set_limit(limit_tokens=1000)
    scope = QuotaScope(tenant_id="default")
    with SessionLocal() as db:
        first = reserve(db, scope, est_tokens=50, run_id="redis-release")
        assert first is not None
        release(db, first)
        db.commit()
    ledger = _ledger()
    assert _redis_values(redis_quota, ledger) == {
        "consumed_tokens": 0,
        "reserved_tokens": 0,
        "consumed_runs": 1,
    }

    with SessionLocal() as db:
        second = reserve(db, scope, est_tokens=50, run_id="redis-expire")
        assert second is not None
        db.commit()
    with SessionLocal() as db:
        row = db.get(QuotaReservation, second)
        assert row is not None
        row.expires_at = now_utc() - timedelta(seconds=1)
        db.commit()
    assert drain_expired_reservations() == 1
    values = _redis_values(redis_quota, ledger)
    assert values["reserved_tokens"] == 0
    assert values["consumed_runs"] == 2
    with SessionLocal() as db:
        row = db.get(QuotaReservation, second)
        assert row is not None
        assert row.state == "expired"

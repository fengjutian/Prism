"""Redis 版熔断器：共享计数、半开单探测。"""

from __future__ import annotations

import fakeredis
import pytest

from app.services.model_providers.circuit import (
    STATE_CLOSED,
    STATE_HALF_OPEN,
    STATE_OPEN,
    RedisCircuitBreaker,
)


@pytest.fixture
def breaker():
    client = fakeredis.FakeRedis(decode_responses=True)
    yield RedisCircuitBreaker(client, window_seconds=60, min_samples=3, error_rate=0.5, cooldown_seconds=60)
    client.flushall()


def test_opens_after_threshold(breaker):
    for _ in range(3):
        assert breaker.allow("p:m") is True
        breaker.record_failure("p:m")
    assert breaker.state("p:m") == STATE_OPEN
    assert breaker.allow("p:m") is False


def test_half_open_allows_only_one_probe(breaker):
    for _ in range(3):
        breaker.record_failure("p:m")
    # 模拟冷却到期：删掉 opened，tripped 仍在。
    breaker._client.delete(breaker._key("p:m", "opened"))
    assert breaker.state("p:m") == STATE_HALF_OPEN
    assert breaker.allow("p:m") is True
    assert breaker.allow("p:m") is False
    assert breaker.state("p:m") == STATE_HALF_OPEN


def test_success_resets(breaker):
    for _ in range(3):
        breaker.record_failure("p:m")
    breaker.record_success("p:m")
    assert breaker.state("p:m") == STATE_CLOSED
    assert breaker.allow("p:m") is True
    assert breaker.snapshot() == {}


def test_failure_counts_average(breaker):
    breaker.record_failure("p:m")
    snapshot = breaker.snapshot()
    assert snapshot["p:m"]["samples"] == 1
    assert snapshot["p:m"]["error_rate"] == 1.0
    assert snapshot["p:m"]["state"] == STATE_CLOSED

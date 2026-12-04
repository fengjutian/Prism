"""熔断器：按 (上游, 真实模型) 维度统计失败率。

## 为什么要有它

上游抖动时，最糟的做法是「继续打」——每一次重试都在给已经挂掉的上游加压，
而且会把用户的等待时间拉长。熔断的做法是：连续失败到阈值就**主动跳过**这个
上游，让请求走 fallback；冷却期后放一个探测请求回来试探。

## 半开只放一个

冷却期结束后进入半开状态，此时**只允许一个**请求过去。
放多了等于没熔断——那段时间的请求会再次把上游打垮。

## 状态是进程内的

多 worker 部署时每个进程各自判断，因此熔断是「近似」的。
要跨副本共享得换成 Redis 计数器（与 `services/governance/rate_limit.py` 的后端抽象同构）。
这一版不做，但接口按 `CircuitBreaker` 协议写，换实现不影响调用方。
"""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Protocol

from app.core.config import settings

logger = logging.getLogger(__name__)

STATE_CLOSED = "closed"
STATE_OPEN = "open"
STATE_HALF_OPEN = "half_open"


class CircuitBreaker(Protocol):
    """熔断器的最小接口。"""

    def allow(self, key: str) -> bool:
        """这个候选现在可以试吗？"""
        ...

    def record_success(self, key: str) -> None:
        ...

    def record_failure(self, key: str) -> None:
        ...

    def state(self, key: str) -> str:
        ...

    def snapshot(self) -> dict[str, dict[str, object]]:
        """给只读接口看的状态快照。"""
        ...


@dataclass
class _Bucket:
    """一个候选的滑动窗口。"""

    samples: deque[tuple[float, bool]] = field(default_factory=deque)
    opened_at: float = 0.0
    # 半开状态下是否已经有探测请求在飞
    probe_in_flight: bool = False

    def prune(self, cutoff: float) -> None:
        while self.samples and self.samples[0][0] <= cutoff:
            self.samples.popleft()

    def error_rate(self) -> float:
        if not self.samples:
            return 0.0
        failures = sum(1 for _, ok in self.samples if not ok)
        return failures / len(self.samples)


class InProcessCircuitBreaker:
    """进程内熔断器。"""

    def __init__(
        self,
        *,
        window_seconds: float = 30.0,
        min_samples: int = 20,
        error_rate: float = 0.5,
        cooldown_seconds: float = 15.0,
    ) -> None:
        self._window = window_seconds
        self._min_samples = min_samples
        self._error_rate = error_rate
        self._cooldown = cooldown_seconds
        self._buckets: dict[str, _Bucket] = {}
        # 可重入锁：snapshot() 会在持锁时调用 state()。
        self._lock = threading.RLock()

    def _bucket(self, key: str) -> _Bucket:
        return self._buckets.setdefault(key, _Bucket())

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        with self._lock:
            bucket = self._bucket(key)
            bucket.prune(now - self._window)
            if not bucket.opened_at:
                return True
            if now - bucket.opened_at < self._cooldown:
                return False
            # 冷却结束 → 半开，只放一个探测请求。
            if bucket.probe_in_flight:
                return False
            bucket.probe_in_flight = True
            return True

    def record_success(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            bucket = self._bucket(key)
            bucket.samples.append((now, True))
            bucket.prune(now - self._window)
            bucket.opened_at = 0.0
            bucket.probe_in_flight = False

    def record_failure(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            bucket = self._bucket(key)
            bucket.samples.append((now, False))
            bucket.prune(now - self._window)
            if bucket.opened_at:
                # 半开时的失败：直接重新打开，冷却从头算。
                bucket.opened_at = now
                bucket.probe_in_flight = False
                return
            if (
                len(bucket.samples) >= self._min_samples
                and bucket.error_rate() > self._error_rate
            ):
                bucket.opened_at = now
                bucket.probe_in_flight = False
                logger.warning(
                    "model circuit opened",
                    extra={
                        "fields": {
                            "key": key,
                            "samples": len(bucket.samples),
                            "error_rate": round(bucket.error_rate(), 3),
                        }
                    },
                )

    def state(self, key: str) -> str:
        now = time.monotonic()
        with self._lock:
            bucket = self._buckets.get(key)
            return self._state_of(bucket, now, self._cooldown)

    @staticmethod
    def _state_of(bucket: _Bucket | None, now: float, cooldown: float) -> str:
        """按桶算出当前状态。**不加锁**——调用方可能已经持着锁。

        冷却时长由调用方传入。
        """
        if bucket is None or not bucket.opened_at:
            return STATE_CLOSED
        if now - bucket.opened_at < cooldown:
            return STATE_OPEN
        return STATE_HALF_OPEN

    def snapshot(self) -> dict[str, dict[str, object]]:
        now = time.monotonic()
        with self._lock:
            result: dict[str, dict[str, object]] = {}
            for key, bucket in self._buckets.items():
                bucket.prune(now - self._window)
                result[key] = {
                    "state": self._state_of(bucket, now, self._cooldown),
                    "samples": len(bucket.samples),
                    "error_rate": round(bucket.error_rate(), 3),
                }
            return result

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()


_breaker: CircuitBreaker | None = None
_breaker_signature: tuple[float, int, float, float] | None = None
_forced = False


def set_circuit_breaker(breaker: CircuitBreaker | None) -> None:
    """测试或自定义部署时替换实现；传 None 恢复按配置构造。"""
    global _breaker, _breaker_signature, _forced
    _breaker = breaker
    _breaker_signature = None
    _forced = breaker is not None


def get_circuit_breaker() -> CircuitBreaker:
    global _breaker, _breaker_signature

    if _forced and _breaker is not None:
        return _breaker
    signature = (
        settings.gateway_circuit_window_seconds,
        settings.gateway_circuit_min_samples,
        settings.gateway_circuit_error_rate,
        settings.gateway_circuit_cooldown_seconds,
    )
    if _breaker is not None and _breaker_signature == signature:
        return _breaker

    _breaker = InProcessCircuitBreaker(
        window_seconds=signature[0],
        min_samples=signature[1],
        error_rate=signature[2],
        cooldown_seconds=signature[3],
    )
    _breaker_signature = signature
    return _breaker


def reset_circuit_breaker() -> None:
    """测试用：清空熔断状态。"""
    breaker = _breaker
    if isinstance(breaker, InProcessCircuitBreaker):
        breaker.reset()

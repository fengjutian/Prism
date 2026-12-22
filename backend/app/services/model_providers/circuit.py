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
from functools import partial
from importlib import import_module
from typing import NamedTuple, Protocol

from app.core.config import settings

_load_redis = partial(import_module, "redis")


logger = logging.getLogger(__name__)

STATE_CLOSED = "closed"
STATE_OPEN = "open"
STATE_HALF_OPEN = "half_open"


class CircuitBreaker(Protocol):
    """熔断器的最小接口。"""

    def allow(self, key: str) -> bool:
        """这个候选现在可以试吗？"""
        ...

    def record_success(self, key: str) -> None: ...

    def record_failure(self, key: str) -> None: ...

    def state(self, key: str) -> str: ...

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
            if len(bucket.samples) >= self._min_samples and bucket.error_rate() > self._error_rate:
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


class RedisCircuitBreaker:
    """Redis 版熔断器：多副本共享同一份计数。

    用固定窗口计数（INCR + EXPIRE）而不是进程内滑动窗口：够用、原子、
    不需要把样本搬来搬去。半开仍只放一个探测请求（`SET NX EX`）。
    计时精度到秒，与进程内实现的毫秒级不同——熔断本来就是近似控制。
    """

    PREFIX = "agent-os:circuit"

    def __init__(
        self,
        client,
        *,
        window_seconds: float = 30.0,
        min_samples: int = 20,
        error_rate: float = 0.5,
        cooldown_seconds: float = 15.0,
    ) -> None:
        self._client = client
        self._window = max(1, int(round(window_seconds)))
        self._min_samples = min_samples
        self._error_rate = error_rate
        self._cooldown = max(1, int(round(cooldown_seconds)))

    def _key(self, key: str, suffix: str) -> str:
        return f"{self.PREFIX}:{key}:{suffix}"

    def allow(self, key: str) -> bool:
        if self._client.get(self._key(key, "opened")):
            return False
        if self._client.get(self._key(key, "tripped")):
            # 冷却结束：只允许一个探测请求。
            return bool(self._client.set(self._key(key, "probe"), 1, nx=True, ex=self._cooldown))
        return True

    def record_success(self, key: str) -> None:
        self._client.delete(
            self._key(key, "opened"),
            self._key(key, "tripped"),
            self._key(key, "probe"),
            self._key(key, "total"),
            self._key(key, "failures"),
        )

    def record_failure(self, key: str) -> None:
        total_key = self._key(key, "total")
        failures_key = self._key(key, "failures")
        pipe = self._client.pipeline()
        pipe.incr(total_key)
        pipe.expire(total_key, self._window)
        pipe.incr(failures_key)
        pipe.expire(failures_key, self._window)
        totals = pipe.execute()
        total = int(totals[0])
        failures = int(totals[2])
        opened_key = self._key(key, "opened")
        if self._client.exists(opened_key):
            self._client.set(opened_key, 1, ex=self._cooldown)
            self._client.delete(self._key(key, "probe"))
            return
        if total >= self._min_samples and failures / max(1, total) > self._error_rate:
            self._client.set(opened_key, 1, ex=self._cooldown)
            self._client.set(self._key(key, "tripped"), 1)
            self._client.delete(self._key(key, "probe"))
            logger.warning(
                "model circuit opened (redis)",
                extra={"fields": {"key": key, "samples": total, "error_rate": round(failures / total, 3)}},
            )

    def state(self, key: str) -> str:
        if self._client.exists(self._key(key, "opened")):
            return STATE_OPEN
        if self._client.exists(self._key(key, "tripped")):
            return STATE_HALF_OPEN
        return STATE_CLOSED

    def snapshot(self) -> dict[str, dict[str, object]]:
        result: dict[str, dict[str, object]] = {}
        pattern = f"{self.PREFIX}:*:total"
        for total_key in self._client.scan_iter(match=pattern, count=100):
            raw = str(total_key)
            prefix = f"{self.PREFIX}:"
            suffix = ":total"
            if not (raw.startswith(prefix) and raw.endswith(suffix)):
                continue
            key = raw[len(prefix) : -len(suffix)]
            total = int(self._client.get(total_key) or 0)
            failures = int(self._client.get(self._key(key, "failures")) or 0)
            result[key] = {
                "state": self.state(key),
                "samples": total,
                "error_rate": round(failures / total, 3) if total else 0.0,
            }
        return result


class _CircuitSignature(NamedTuple):
    """熔断器构造参数的指纹：改任一配置就重建实例。"""

    backend: str
    redis_url: str
    window_seconds: float
    min_samples: int
    error_rate: float
    cooldown_seconds: float


_breaker: CircuitBreaker | None = None
_breaker_signature: _CircuitSignature | None = None
_tool_search_breaker: CircuitBreaker | None = None
_tool_search_signature: _CircuitSignature | None = None


def _build_redis_breaker(signature: _CircuitSignature) -> CircuitBreaker | None:
    try:
        redis = _load_redis()
    except Exception:  # noqa: BLE001 - 可选依赖
        logger.warning("GATEWAY_CIRCUIT_BACKEND=redis 但未安装 redis，回退进程内熔断")
        return None
    try:
        client = redis.Redis.from_url(
            settings.redis_url,
            decode_responses=True,
            socket_timeout=1.0,
            socket_connect_timeout=1.0,
        )
        client.ping()
    except Exception:  # noqa: BLE001 - Redis 不可用时不让整个服务起不来
        logger.warning("Redis 熔断后端不可用，回退进程内熔断")
        return None
    return RedisCircuitBreaker(
        client,
        window_seconds=signature.window_seconds,
        min_samples=signature.min_samples,
        error_rate=signature.error_rate,
        cooldown_seconds=signature.cooldown_seconds,
    )


def get_circuit_breaker() -> CircuitBreaker:
    global _breaker, _breaker_signature

    signature = _CircuitSignature(
        settings.gateway_circuit_backend,
        settings.redis_url,
        settings.gateway_circuit_window_seconds,
        settings.gateway_circuit_min_samples,
        settings.gateway_circuit_error_rate,
        settings.gateway_circuit_cooldown_seconds,
    )
    if _breaker is not None and _breaker_signature == signature:
        return _breaker

    if settings.gateway_circuit_backend == "redis":
        redis_breaker = _build_redis_breaker(signature)
        if redis_breaker is not None:
            _breaker = redis_breaker
            _breaker_signature = signature
            return _breaker

    _breaker = InProcessCircuitBreaker(
        window_seconds=signature.window_seconds,
        min_samples=signature.min_samples,
        error_rate=signature.error_rate,
        cooldown_seconds=signature.cooldown_seconds,
    )
    _breaker_signature = signature
    return _breaker


def get_tool_search_circuit_breaker() -> CircuitBreaker:
    """Return a Redis-backed circuit for semantic retrieval when configured."""
    global _tool_search_breaker, _tool_search_signature

    threshold = max(1, settings.tool_search_embedding_failure_threshold)
    signature = _CircuitSignature(
        settings.gateway_circuit_backend,
        settings.redis_url,
        max(5.0, settings.tool_search_embedding_cooldown_seconds),
        threshold,
        0.0,
        settings.tool_search_embedding_cooldown_seconds,
    )
    if _tool_search_breaker is not None and _tool_search_signature == signature:
        return _tool_search_breaker
    if signature.backend == "redis":
        breaker = _build_redis_breaker(signature)
        if breaker is not None:
            _tool_search_breaker = breaker
            _tool_search_signature = signature
            return breaker
    _tool_search_breaker = InProcessCircuitBreaker(
        window_seconds=signature.window_seconds,
        min_samples=signature.min_samples,
        error_rate=signature.error_rate,
        cooldown_seconds=signature.cooldown_seconds,
    )
    _tool_search_signature = signature
    return _tool_search_breaker

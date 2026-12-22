"""Redis-backed token quota counters (optional horizontal scaling).

The DB ledger remains the durable record (limits, reservations, audit/usage reports);
Redis holds the hot counters used to admit or reject a model call across replicas.
Reservation TTLs keep leaked counters bounded if a process crashes before settle.
"""

from __future__ import annotations

import logging
from functools import partial
from importlib import import_module
from typing import Any

from redis.exceptions import WatchError

from app.core.config import settings

_load_redis = partial(import_module, "redis")


logger = logging.getLogger(__name__)

KEY_PREFIX = "agent-os:quota:"
_FIELDS = ("consumed_tokens", "reserved_tokens", "consumed_runs", "reserved_runs")

_client: Any = None
_client_signature: str | None = None
_forced = False


def set_quota_redis_client(client: Any) -> None:
    """Inject a Redis client (tests / custom deployments). None restores config."""
    global _client, _client_signature, _forced
    _client = client
    _client_signature = None
    _forced = client is not None


def reset_quota_redis_client() -> None:
    set_quota_redis_client(None)


def _get_client() -> Any:
    global _client, _client_signature
    if _forced and _client is not None:
        return _client
    url = settings.redis_url
    if not url:
        raise RuntimeError("GATEWAY_QUOTA_BACKEND=redis 但未配置 REDIS_URL")
    if _client is None or _client_signature != url:
        redis = _load_redis()

        _client = redis.Redis.from_url(url, decode_responses=True)
        _client_signature = url
    return _client


def _int(raw: dict[Any, Any], field: str) -> int:
    return int(raw.get(field, raw.get(field.encode(), 0)) or 0)


def key_for(*, tenant_id: str, scope_type: str, scope_id: str, window_kind: str, window_start: str) -> str:
    return f"{KEY_PREFIX}{tenant_id}:{scope_type}:{scope_id}:{window_kind}:{window_start}"


def reserve(
    key: str,
    *,
    est_tokens: int,
    limit_tokens: int,
    run_inc: int,
    limit_runs: int | None,
    ttl_seconds: int,
) -> bool:
    """Atomically check limits and reserve tokens/runs. False means over quota."""
    client = _get_client()
    with client.pipeline() as pipe:
        while True:
            try:
                pipe.watch(key)
                raw = pipe.hgetall(key)
                consumed = _int(raw, "consumed_tokens")
                reserved = _int(raw, "reserved_tokens")
                consumed_runs = _int(raw, "consumed_runs")
                reserved_runs = _int(raw, "reserved_runs")
                if consumed + reserved + est_tokens > limit_tokens:
                    pipe.unwatch()
                    return False
                if limit_runs is not None and consumed_runs + reserved_runs + run_inc > limit_runs:
                    pipe.unwatch()
                    return False
                pipe.multi()
                pipe.hincrby(key, "reserved_tokens", est_tokens)
                if run_inc:
                    pipe.hincrby(key, "reserved_runs", run_inc)
                pipe.expire(key, max(60, int(ttl_seconds)))
                pipe.execute()
                return True
            except WatchError:
                continue


def _adjust(key: str, deltas: dict[str, int], *, ttl_seconds: int | None = None) -> None:
    client = _get_client()
    with client.pipeline() as pipe:
        while True:
            try:
                pipe.watch(key)
                raw = pipe.hgetall(key)
                values = {field: _int(raw, field) for field in _FIELDS}
                for field, delta in deltas.items():
                    values[field] = max(0, values[field] + delta)
                pipe.multi()
                pipe.hset(key, mapping={field: str(value) for field, value in values.items()})
                if ttl_seconds is not None:
                    pipe.expire(key, max(60, int(ttl_seconds)))
                pipe.execute()
                return
            except WatchError:
                continue


def settle(key: str, *, reserved_tokens: int, actual_tokens: int, run_counted: bool, ttl_seconds: int) -> None:
    deltas = {
        "reserved_tokens": -reserved_tokens,
        "consumed_tokens": actual_tokens,
    }
    if run_counted:
        deltas["reserved_runs"] = -1
        deltas["consumed_runs"] = 1
    _adjust(key, deltas, ttl_seconds=ttl_seconds)


def release(key: str, *, reserved_tokens: int, run_counted: bool, ttl_seconds: int) -> None:
    deltas = {"reserved_tokens": -reserved_tokens}
    if run_counted:
        deltas["reserved_runs"] = -1
        deltas["consumed_runs"] = 1
    _adjust(key, deltas, ttl_seconds=ttl_seconds)


def read(key: str) -> dict[str, int]:
    raw = _get_client().hgetall(key)
    return {field: _int(raw, field) for field in _FIELDS}

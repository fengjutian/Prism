"""Redis-backed concurrency slots with an in-process/no-Redis fallback."""

from __future__ import annotations

import asyncio
import logging
import time
from functools import partial
from importlib import import_module
from uuid import uuid4

from app.core.config import settings

_load_redis = partial(import_module, "redis")


logger = logging.getLogger(__name__)

_ACQUIRE = """
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', ARGV[1])
if redis.call('ZCARD', KEYS[1]) >= tonumber(ARGV[2]) then return 0 end
redis.call('ZADD', KEYS[1], ARGV[3], ARGV[4])
redis.call('EXPIRE', KEYS[1], ARGV[5])
return 1
"""
_client = None
_client_url = ""


def _redis_client():
    global _client, _client_url
    if not settings.redis_url:
        return None
    if _client is not None and _client_url == settings.redis_url:
        return _client
    try:
        Redis = _load_redis().Redis

        candidate = Redis.from_url(
            settings.redis_url,
            decode_responses=True,
            socket_timeout=1.0,
            socket_connect_timeout=1.0,
        )
        candidate.ping()
    except Exception:
        logger.warning("distributed subagent slots unavailable; using local limit", exc_info=True)
        return None
    _client = candidate
    _client_url = settings.redis_url
    return candidate


class DistributedSlot:
    def __init__(self, key: str, *, limit: int, ttl_seconds: float, wait_seconds: float) -> None:
        self.key = f"agent-os:subagent-slots:{key}"
        self.limit = max(1, limit)
        self.ttl_seconds = max(5, int(ttl_seconds))
        self.wait_seconds = max(1.0, wait_seconds)
        self.token = uuid4().hex
        self.client = _redis_client()
        self.acquired = False

    async def __aenter__(self):
        if self.client is None:
            return self
        deadline = time.monotonic() + self.wait_seconds
        while time.monotonic() < deadline:
            now_ms = int(time.time() * 1000)
            expires_ms = now_ms + self.ttl_seconds * 1000
            acquired = await asyncio.to_thread(
                self.client.eval,
                _ACQUIRE,
                1,
                self.key,
                now_ms,
                self.limit,
                expires_ms,
                self.token,
                self.ttl_seconds,
            )
            if acquired:
                self.acquired = True
                return self
            await asyncio.sleep(0.1)
        raise TimeoutError("distributed subagent concurrency limit")

    async def __aexit__(self, _exc_type, _exc, _traceback) -> None:
        if self.client is not None and self.acquired:
            await asyncio.to_thread(self.client.zrem, self.key, self.token)

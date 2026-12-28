"""Hierarchical hard budgets propagated across model retries and reviewer runs."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import partial
from importlib import import_module
from uuid import uuid4

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.services.usage_reporting.pricing import current_price_table

_load_redis = partial(import_module, "redis")

logger = logging.getLogger(__name__)

_RESERVE_LUA = """
local used_t = tonumber(redis.call('HGET', KEYS[1], 'tokens') or '0')
local held_t = tonumber(redis.call('HGET', KEYS[1], 'held_tokens') or '0')
local used_c = tonumber(redis.call('HGET', KEYS[1], 'cost') or '0')
local held_c = tonumber(redis.call('HGET', KEYS[1], 'held_cost') or '0')
if tonumber(ARGV[3]) > 0 and used_t + held_t + tonumber(ARGV[1]) > tonumber(ARGV[3]) then return 0 end
if tonumber(ARGV[4]) > 0 and used_c + held_c + tonumber(ARGV[2]) > tonumber(ARGV[4]) then return 0 end
redis.call('HINCRBY', KEYS[1], 'held_tokens', ARGV[1])
redis.call('HINCRBY', KEYS[1], 'held_cost', ARGV[2])
redis.call('EXPIRE', KEYS[1], ARGV[5])
return 1
"""

_SETTLE_LUA = """
redis.call('HINCRBY', KEYS[1], 'held_tokens', -tonumber(ARGV[1]))
redis.call('HINCRBY', KEYS[1], 'held_cost', -tonumber(ARGV[2]))
redis.call('HINCRBY', KEYS[1], 'tokens', tonumber(ARGV[3]))
redis.call('HINCRBY', KEYS[1], 'cost', tonumber(ARGV[4]))
redis.call('EXPIRE', KEYS[1], ARGV[5])
return 1
"""


@dataclass
class BudgetAccount:
    scope_type: str
    scope_id: str
    token_limit: int | None = None
    cost_limit_micros: int | None = None
    ttl_seconds: int = 1800
    consumed_tokens: int = 0
    consumed_cost_micros: int = 0
    held_tokens: int = 0
    held_cost_micros: int = 0
    lock: threading.RLock = field(default_factory=threading.RLock, repr=False)

    @property
    def key(self) -> str:
        return f"agent-os:hard-budget:{self.scope_type}:{self.scope_id}"


@dataclass
class BudgetReservation:
    accounts: tuple[BudgetAccount, ...]
    reserved_tokens: int
    reserved_cost_micros: int
    redis_accounts: tuple[BudgetAccount, ...]
    id: str = field(default_factory=lambda: uuid4().hex)
    settled: bool = False
    _settlement_lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)

    def settle(self, *, actual_tokens: int | None, actual_cost_micros: int | None) -> None:
        tokens = self.reserved_tokens if actual_tokens is None else max(0, actual_tokens)
        cost = self.reserved_cost_micros if actual_cost_micros is None else max(0, actual_cost_micros)
        # Cancellation and the model completion callback can race on the same hold.
        with self._settlement_lock:
            if self.settled:
                return
            self.settled = True
        for account in self.accounts:
            with account.lock:
                account.held_tokens = max(0, account.held_tokens - self.reserved_tokens)
                account.held_cost_micros = max(0, account.held_cost_micros - self.reserved_cost_micros)
                account.consumed_tokens += tokens
                account.consumed_cost_micros += cost
        client = _redis_client()
        if client is not None:
            for account in self.redis_accounts:
                try:
                    client.eval(
                        _SETTLE_LUA,
                        1,
                        account.key,
                        self.reserved_tokens,
                        self.reserved_cost_micros,
                        tokens,
                        cost,
                        account.ttl_seconds,
                    )
                except Exception:
                    logger.warning("hard-budget Redis settlement failed", exc_info=True)

    def release(self) -> None:
        self.settle(actual_tokens=0, actual_cost_micros=0)


_accounts_var: ContextVar[tuple[BudgetAccount, ...]] = ContextVar("hard_budget_accounts", default=())
_redis = None
_redis_url = ""


def _redis_client():
    global _redis, _redis_url
    if not settings.redis_url:
        return None
    if _redis is not None and _redis_url == settings.redis_url:
        return _redis
    try:
        Redis = _load_redis().Redis

        client = Redis.from_url(
            settings.redis_url,
            decode_responses=True,
            socket_timeout=1.0,
            socket_connect_timeout=1.0,
        )
        client.ping()
    except Exception:
        logger.warning("hard-budget Redis unavailable; using process-local atomic ledger", exc_info=True)
        return None
    _redis = client
    _redis_url = settings.redis_url
    return client


@contextmanager
def budget_scope(accounts: list[BudgetAccount]) -> Iterator[None]:
    # A nested batch must still charge every enclosing account, even if it
    # declares no limits of its own. Do not reserve the same object twice.
    combined = {id(account): account for account in (*_accounts_var.get(), *accounts)}
    token = _accounts_var.set(tuple(combined.values()))
    try:
        yield
    finally:
        _accounts_var.reset(token)


def reserve_hard_budget(*, model: str, input_tokens: int, output_tokens: int) -> BudgetReservation | None:
    accounts = _accounts_var.get()
    if not accounts:
        return None
    tokens = max(0, input_tokens) + max(0, output_tokens)
    cost = current_price_table().cost_micros(model, input_tokens, output_tokens)
    if any(account.cost_limit_micros for account in accounts) and cost is None:
        raise AppError(
            ErrorCode.QUOTA_EXCEEDED,
            "cost budget cannot be enforced because the model has no configured price",
            status_code=429,
        )
    cost_micros = int(cost or 0)
    reserved_local: list[BudgetAccount] = []
    reserved_redis: list[BudgetAccount] = []
    client = _redis_client()
    try:
        for account in accounts:
            with account.lock:
                token_limit = int(account.token_limit or 0)
                cost_limit = int(account.cost_limit_micros or 0)
                if token_limit and account.consumed_tokens + account.held_tokens + tokens > token_limit:
                    raise _budget_exceeded(account)
                projected_cost = account.consumed_cost_micros + account.held_cost_micros + cost_micros
                if cost_limit and projected_cost > cost_limit:
                    raise _budget_exceeded(account)
                if client is not None:
                    allowed = client.eval(
                        _RESERVE_LUA,
                        1,
                        account.key,
                        tokens,
                        cost_micros,
                        token_limit,
                        cost_limit,
                        account.ttl_seconds,
                    )
                    if not allowed:
                        raise _budget_exceeded(account)
                    reserved_redis.append(account)
                account.held_tokens += tokens
                account.held_cost_micros += cost_micros
                reserved_local.append(account)
    except Exception:
        rollback = BudgetReservation(
            accounts=tuple(reserved_local),
            reserved_tokens=tokens,
            reserved_cost_micros=cost_micros,
            redis_accounts=tuple(reserved_redis),
        )
        rollback.release()
        raise
    return BudgetReservation(
        accounts=accounts,
        reserved_tokens=tokens,
        reserved_cost_micros=cost_micros,
        redis_accounts=tuple(reserved_redis),
    )


def _budget_exceeded(account: BudgetAccount) -> AppError:
    return AppError(
        ErrorCode.QUOTA_EXCEEDED,
        f"{account.scope_type} hard budget exhausted",
        status_code=429,
        details={"scope_type": account.scope_type, "scope_id": account.scope_id},
    )


def account_snapshot(account: BudgetAccount) -> dict[str, int | str | None]:
    return {
        "scope_type": account.scope_type,
        "scope_id": account.scope_id,
        "token_limit": account.token_limit,
        "cost_limit_micros": account.cost_limit_micros,
        "consumed_tokens": account.consumed_tokens,
        "consumed_cost_micros": account.consumed_cost_micros,
        "held_tokens": account.held_tokens,
        "held_cost_micros": account.held_cost_micros,
        "observed_at_ms": int(time.time() * 1000),
    }

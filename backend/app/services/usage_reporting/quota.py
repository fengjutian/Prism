"""硬配额：预留 → 结算。

## 为什么是「事前预留」而不是「事后统计」

事后统计有两个洞：

1. **看不见工具循环**。一次运行可能触发 N 次模型调用（默认上限 1000 轮 → 1001 次请求），
   而按「运行次数」计的配额完全看不出来。
2. **内部路径绕过**。子代理、定时任务、记忆提炼都不经过 HTTP 入口，
   事后按入口统计的配额对它们一律失效。

所以配额必须**在调模型之前**拦住：先按预估量占住额度，用完再按真实用量结算。

## 预估不是计费依据

`est = ceil(prompt_chars / 3.2) + MODEL_MAX_OUTPUT_TOKENS` 是**上界估计**，
只用来做准入判断。模型返回真实 usage 后立刻按真实值结算；
模型没上报时按预留额结算，并标 `usage_source=reserved`——
绝不把预估值写进 `runs.prompt_tokens`（那会让报表里的数字看起来像真实计量）。

## 并发正确性

靠一条**带条件的原子 UPDATE**，不是「先查后写」：

    UPDATE quota_ledgers
       SET reserved_tokens = reserved_tokens + :est
     WHERE id = :id
       AND consumed_tokens + reserved_tokens + :est <= :limit_tokens

受影响行数为 0 就是超限。两个并发请求不会都读到「还有余额」——
数据库在写这一行时把它们串起来了。

## 事务边界

**配额写操作与调用方共用同一个会话**，不另开连接。

理由是 SQLite 的写锁：调用方（Agent 运行时）在跑一次模型调用期间
**本来就持有写事务**（Run 行已经 INSERT 还没提交）。配额若用独立连接去写，
就会跟调用方抢写锁——写锁只有一把，于是变成「运行时等模型、模型等配额」
的互相等待。共用会话就没有第二个连接，也就没有这个死锁。

代价是配额的额度随调用方的事务一起提交：
运行成功 → 一起提交；运行失败 → `finalize_failure` 的 rollback 一起回滚
（失败运行的消耗不计入配额，这与用量报表的口径一致——没上报 token 的运行
本来就不进报表）。
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core import runtime_config
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.tenancy import current_tenant
from app.db.result import affected_rows
from app.db.session import SessionLocal
from app.models.entities import QuotaLedger, QuotaLimit, QuotaReservation, now_utc
from app.services.usage_reporting import tokenizer

logger = logging.getLogger(__name__)

# 状态
STATE_HELD = "held"
STATE_SETTLED = "settled"
STATE_RELEASED = "released"
STATE_EXPIRED = "expired"

# 每个字符约折多少 token（偏保守的上界估计）。
CHARS_PER_TOKEN = 3.2


@dataclass(frozen=True)
class QuotaScope:
    """一次配额检查的作用域。"""

    key_id: str | None = None
    user_id: str | None = None
    agent_id: str | None = None
    tenant_id: str = ""

    def chain(self) -> list[tuple[str, str]]:
        """作用域回退链：key → user → agent → tenant → global。

        越具体的越优先。`user` 在 key 之后：一个人可以有多把 API Key，
        没有 key 级限额时应当归并到「人」的额度，而不是换一把密钥就绕过。
        没给 key 的内部调用（定时任务、记忆提炼）会落到 user / agent / tenant /
        global，**不会**变成「无配额放行」。
        """
        items: list[tuple[str, str]] = []
        if self.key_id:
            items.append(("key", self.key_id))
        if self.user_id:
            items.append(("user", self.user_id))
        if self.agent_id:
            items.append(("agent", self.agent_id))
        tenant = self.tenant_id or current_tenant()
        items.append(("tenant", tenant))
        items.append(("global", ""))
        return items


@dataclass(frozen=True)
class EffectiveQuota:
    """最终生效的配额。"""

    scope_type: str
    scope_id: str
    window_kind: str
    limit_tokens: int
    limit_runs: int | None
    # db = 来自数据库的限额行；env = 来自默认配置
    source: str


def estimate_tokens_from_chars(chars: int) -> int:
    """把字符数折算成 token（纯输入侧口径）。

    与 `estimate_input_tokens` 同一系数，只是直接吃字符数——
    上下文占用分解按分项量字符，用它折算成 token。
    """
    return math.ceil(max(0, chars) / CHARS_PER_TOKEN)


def estimate_input_tokens(messages: list[dict[str, Any]]) -> int:
    """按配置的 tokenizer 预估这次请求的**输入** token（不含输出上界）。

    这是**上下文占用**口径：只看这次请求带进去的内容。
    输出上界不归它管——那是 `estimate_tokens` 的事。
    默认 `chars/3.2`，与 P4 之前完全一致；`GATEWAY_TOKENIZER=tiktoken`
    且装了可选依赖时改用真实分词器。
    """
    return tokenizer.count_messages(messages)


def estimate_tokens(messages: list[dict[str, Any]]) -> int:
    """按字符数预估这次请求的 token 消耗（含输出上界）。

    这是**准入门槛**，不是计费依据：中文偏乐观、代码偏保守都不影响结算。
    """
    return estimate_input_tokens(messages) + max(0, runtime_config.get_setting("model_max_output_tokens"))


def window_bounds(kind: str, now: datetime | None = None) -> tuple[datetime, datetime]:
    """算出当前窗口的 [起点, 终点)。"""
    moment = now or now_utc()
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    if kind == "hour":
        start = moment.replace(minute=0, second=0, microsecond=0)
        return start, start + timedelta(hours=1)
    if kind == "month":
        start = moment.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        if start.month == 12:
            nxt = start.replace(year=start.year + 1, month=1)
        else:
            nxt = start.replace(month=start.month + 1)
        return start, nxt
    start = moment.replace(hour=0, minute=0, second=0, microsecond=0)
    return start, start + timedelta(days=1)


def _env_default(scope_type: str, window_kind: str) -> int:
    """数据库里没有对应限额时，用默认配置兜底。"""
    if window_kind != "day":
        return 0
    return {
        "key": settings.quota_key_daily_tokens,
        "agent": settings.quota_agent_daily_tokens,
        "tenant": settings.quota_tenant_daily_tokens,
        "global": settings.quota_global_daily_tokens,
    }.get(scope_type, 0)


def _redis_enabled() -> bool:
    return settings.gateway_quota_backend.strip().lower() == "redis"


def _redis_key(ledger: QuotaLedger) -> str:
    from app.services.usage_reporting import quota_redis

    start = ledger.window_start
    if start.tzinfo is not None:
        start = start.astimezone(UTC).replace(tzinfo=None)
    return quota_redis.key_for(
        tenant_id=ledger.tenant_id,
        scope_type=ledger.scope_type,
        scope_id=ledger.scope_id,
        window_kind=ledger.window_kind,
        window_start=start.isoformat(),
    )


def _redis_ttl(ledger: QuotaLedger) -> int:
    _start, end = window_bounds(ledger.window_kind, ledger.window_start)
    return max(60, int((end - now_utc()).total_seconds() + settings.quota_reservation_ttl_seconds))


def _quota_exceeded(quota: EffectiveQuota, used: int) -> AppError:
    return AppError(
        ErrorCode.QUOTA_EXCEEDED,
        f"配额已用尽（{quota.window_kind} 窗口，上限 {quota.limit_tokens} token）",
        status_code=429,
        details={
            "limit_tokens": quota.limit_tokens,
            "used_tokens": used,
            "scope_type": quota.scope_type,
            "window_kind": quota.window_kind,
            "resets_at": window_bounds(quota.window_kind)[1].isoformat(),
        },
        headers={"Retry-After": "60"},
    )


def _redis_used(key: str | None, db: Session, ledger: QuotaLedger) -> int:
    if key is not None:
        try:
            from app.services.usage_reporting import quota_redis

            data = quota_redis.read(key)
            return data["consumed_tokens"] + data["reserved_tokens"]
        except Exception:  # noqa: BLE001 - status fallback only
            logger.warning("redis quota status read failed", exc_info=True)
    return _read_usage(db, ledger)


def resolve_quota(db: Session, scope: QuotaScope, window_kind: str = "day") -> EffectiveQuota | None:
    """找出这次请求实际适用的配额。

    逐级回退：key → user → agent → tenant → global。**先命中先用**——
    不做「多个层级都要满足」的交集，理由是更具体的层级通常是更紧的那个，
    交集会让「给某个密钥单独放宽」这种常见操作反而无效。
    """
    for scope_type, scope_id in scope.chain():
        row = db.scalar(
            select(QuotaLimit).where(
                QuotaLimit.scope_type == scope_type,
                QuotaLimit.scope_id == scope_id,
                QuotaLimit.window_kind == window_kind,
            )
        )
        if row is not None:
            return EffectiveQuota(
                scope_type=scope_type,
                scope_id=scope_id,
                window_kind=window_kind,
                limit_tokens=row.limit_tokens,
                limit_runs=row.limit_runs,
                source="db",
            )
        fallback = _env_default(scope_type, window_kind)
        if fallback > 0:
            return EffectiveQuota(
                scope_type=scope_type,
                scope_id=scope_id,
                window_kind=window_kind,
                limit_tokens=fallback,
                limit_runs=None,
                source="env",
            )
    return None


def _get_or_create_ledger(db: Session, quota: EffectiveQuota, window_start: datetime) -> QuotaLedger:
    ledger = db.scalar(
        select(QuotaLedger).where(
            QuotaLedger.scope_type == quota.scope_type,
            QuotaLedger.scope_id == quota.scope_id,
            QuotaLedger.window_kind == quota.window_kind,
            QuotaLedger.window_start == window_start,
        )
    )
    if ledger is not None:
        return ledger
    ledger = QuotaLedger(
        scope_type=quota.scope_type,
        scope_id=quota.scope_id,
        window_kind=quota.window_kind,
        window_start=window_start,
    )
    try:
        # SAVEPOINT：并发首次预留时可能撞唯一约束。
        # 撞了只回滚这一段（嵌套事务），不能把调用方的事务一起回滚——
        # 那会把调用方刚写的东西（比如刚插入的 Run 行）一起丢掉。
        with db.begin_nested():
            db.add(ledger)
            db.flush()
    except IntegrityError:
        existing = db.scalar(
            select(QuotaLedger).where(
                QuotaLedger.scope_type == quota.scope_type,
                QuotaLedger.scope_id == quota.scope_id,
                QuotaLedger.window_kind == quota.window_kind,
                QuotaLedger.window_start == window_start,
            )
        )
        if existing is None:
            raise
        return existing
    return ledger


def _already_counted_run(db: Session, ledger_id: str, run_id: str) -> bool:
    """这个 run 在这个账本上是否已经记过一次「运行数」。

    HITL 审批挂起后续跑同一个 run 时，靠这条避免重复计一次运行。
    """
    existing = db.scalar(
        select(QuotaReservation.id).where(
            QuotaReservation.ledger_id == ledger_id,
            QuotaReservation.run_id == run_id,
            QuotaReservation.run_counted.is_(True),
        )
    )
    return existing is not None


def reserve(
    db: Session,
    scope: QuotaScope,
    *,
    est_tokens: int,
    run_id: str,
    window_kind: str = "day",
) -> str | None:
    """预留额度。返回预留 id（None 表示这次请求不受配额限制）。

    **不提交**：额度随调用方的事务一起提交（见上面的「事务边界」）。
    超限时抛 `AppError(QUOTA_EXCEEDED)`。
    """
    if not settings.quota_enabled:
        return None

    quota = resolve_quota(db, scope, window_kind)
    if quota is None or quota.limit_tokens <= 0:
        return None

    start, _ = window_bounds(window_kind)
    ledger = _get_or_create_ledger(db, quota, start)

    # 这个 run 之前记过运行数没有？记过就不重复记。
    run_inc = 0 if _already_counted_run(db, ledger.id, run_id) else 1

    redis_key: str | None = None
    redis_allowed: bool | None = None
    if _redis_enabled():
        from app.services.usage_reporting import quota_redis

        try:
            redis_key = _redis_key(ledger)
            redis_allowed = quota_redis.reserve(
                redis_key,
                est_tokens=est_tokens,
                limit_tokens=quota.limit_tokens,
                run_inc=run_inc,
                limit_runs=quota.limit_runs,
                ttl_seconds=_redis_ttl(ledger),
            )
        except Exception:  # noqa: BLE001 - Redis outage falls back to the DB gate
            logger.warning("redis quota unavailable; falling back to database quota", exc_info=True)
            redis_allowed = None

    if redis_allowed is False:
        # **不 rollback**：这是调用方的事务，回滚它会把调用方的工作一起丢掉。
        raise _quota_exceeded(quota, _redis_used(redis_key, db, ledger))
    if redis_allowed is True:
        # Redis 已原子准入；DB 只做账本同步（不再用条件 UPDATE 重复拦一次）。
        db.execute(
            update(QuotaLedger)
            .where(QuotaLedger.id == ledger.id, QuotaLedger.tenant_id == current_tenant())
            .values(
                reserved_tokens=QuotaLedger.reserved_tokens + est_tokens,
                reserved_runs=QuotaLedger.reserved_runs + run_inc,
            )
            .execution_options(synchronize_session=False)
        )
    else:
        conditions = [
            QuotaLedger.id == ledger.id,
            # 租户过滤只作用于 SELECT，批量 UPDATE 必须自己带上条件。
            QuotaLedger.tenant_id == current_tenant(),
            QuotaLedger.consumed_tokens + QuotaLedger.reserved_tokens + est_tokens <= quota.limit_tokens,
        ]
        if quota.limit_runs is not None:
            conditions.append(QuotaLedger.consumed_runs + QuotaLedger.reserved_runs + run_inc <= quota.limit_runs)

        result = db.execute(
            update(QuotaLedger)
            .where(*conditions)
            .values(
                reserved_tokens=QuotaLedger.reserved_tokens + est_tokens,
                reserved_runs=QuotaLedger.reserved_runs + run_inc,
            )
            .execution_options(synchronize_session=False)
        )
        if affected_rows(result) == 0:
            # **不 rollback**：这是调用方的事务，回滚它会把调用方的工作一起丢掉
            # （比如刚插入的 Run 行）。UPDATE 命中 0 行不是错误，事务仍然有效。
            raise _quota_exceeded(quota, _read_usage(db, ledger))

    reservation = QuotaReservation(
        run_id=run_id,
        ledger_id=ledger.id,
        reserved_tokens=est_tokens,
        state=STATE_HELD,
        run_counted=bool(run_inc),
        expires_at=now_utc() + timedelta(seconds=settings.quota_reservation_ttl_seconds),
    )
    db.add(reservation)
    db.flush()
    return reservation.id


def _read_usage(db: Session, ledger: QuotaLedger) -> int:
    row = db.execute(
        select(QuotaLedger.consumed_tokens + QuotaLedger.reserved_tokens).where(QuotaLedger.id == ledger.id)
    ).scalar()
    return int(row or 0)


def settle(
    db: Session,
    reservation_id: str,
    *,
    actual_tokens: int | None,
) -> None:
    """按真实用量结算预留；模型没上报时按预留额结算。

    `actual_tokens=None` 表示「上游没报 usage」——这时不能当 0 记账
    （那是把「不知道」当成「没消耗」），按预留额保守结算。

    **不提交**：随调用方的事务一起提交。
    """
    reservation = db.get(QuotaReservation, reservation_id)
    if reservation is None or reservation.state != STATE_HELD:
        return
    ledger = db.get(QuotaLedger, reservation.ledger_id)
    if ledger is None:
        return
    consumed = actual_tokens if actual_tokens is not None else reservation.reserved_tokens
    reserved_tokens = reservation.reserved_tokens
    run_counted = reservation.run_counted
    reservation.settled_tokens = consumed
    reservation.state = STATE_SETTLED
    ledger.consumed_tokens += consumed
    ledger.reserved_tokens = max(0, ledger.reserved_tokens - reserved_tokens)
    if run_counted:
        ledger.consumed_runs += 1
        ledger.reserved_runs = max(0, ledger.reserved_runs - 1)
        reservation.run_counted = False
    db.flush()
    if _redis_enabled():
        from app.services.usage_reporting import quota_redis

        try:
            quota_redis.settle(
                _redis_key(ledger),
                reserved_tokens=reserved_tokens,
                actual_tokens=consumed,
                run_counted=run_counted,
                ttl_seconds=_redis_ttl(ledger),
            )
        except Exception:  # noqa: BLE001 - DB ledger already updated; Redis TTL bounds drift
            logger.warning("redis quota settle failed", exc_info=True)


def release(db: Session, reservation_id: str, *, expired: bool = False) -> None:
    """释放预留（全额退回）。

    用于「首 token 之前就失败」的情况——那次调用确实没拿到任何内容，
    不该占着额度。但**运行数照记**：这次运行确实发生过
    （`runs` 表里也有一条失败记录），少记会让配额比报表更松。

    **不提交**：随调用方的事务一起提交。
    """
    reservation = db.get(QuotaReservation, reservation_id)
    if reservation is None or reservation.state != STATE_HELD:
        return
    ledger = db.get(QuotaLedger, reservation.ledger_id)
    if ledger is None:
        return
    reservation.state = STATE_EXPIRED if expired else STATE_RELEASED
    reservation.settled_tokens = 0
    reserved_tokens = reservation.reserved_tokens
    run_counted = reservation.run_counted
    ledger.reserved_tokens = max(0, ledger.reserved_tokens - reserved_tokens)
    if run_counted:
        ledger.consumed_runs += 1
        ledger.reserved_runs = max(0, ledger.reserved_runs - 1)
        reservation.run_counted = False
    db.flush()
    if _redis_enabled():
        from app.services.usage_reporting import quota_redis

        try:
            quota_redis.release(
                _redis_key(ledger),
                reserved_tokens=reserved_tokens,
                run_counted=run_counted,
                ttl_seconds=_redis_ttl(ledger),
            )
        except Exception:  # noqa: BLE001 - DB ledger already updated; Redis TTL bounds drift
            logger.warning("redis quota release failed", exc_info=True)


def drain_expired_reservations(
    db: Session | None = None,
) -> int:
    """回收过期的预留，返回回收条数。

    进程崩了的时候预留没人结算，额度会被永久占住——
    所以必须有这条兜底路径（后台循环 + 测试里直接调用）。

    只有**已提交**的预留才回收：还在飞行中的预留（未提交）不在库里，
    不会被误回收。
    """
    if db is not None:
        return _drain(db)
    with SessionLocal() as session:
        return _drain(session)


def _drain(db: Session) -> int:
    now = now_utc()
    stale = db.scalars(
        select(QuotaReservation).where(
            QuotaReservation.state == STATE_HELD,
            QuotaReservation.expires_at < now,
        )
    ).all()
    for reservation in stale:
        ledger = db.get(QuotaLedger, reservation.ledger_id)
        reserved_tokens = reservation.reserved_tokens
        run_counted = reservation.run_counted
        if ledger is not None:
            ledger.reserved_tokens = max(0, ledger.reserved_tokens - reserved_tokens)
            if run_counted:
                ledger.consumed_runs += 1
                ledger.reserved_runs = max(0, ledger.reserved_runs - 1)
            if _redis_enabled():
                from app.services.usage_reporting import quota_redis

                try:
                    quota_redis.release(
                        _redis_key(ledger),
                        reserved_tokens=reserved_tokens,
                        run_counted=run_counted,
                        ttl_seconds=_redis_ttl(ledger),
                    )
                except Exception:  # noqa: BLE001 - TTL bounds drift after a crash
                    logger.warning("redis quota expired release failed", exc_info=True)
        reservation.state = STATE_EXPIRED
        reservation.settled_tokens = 0
        reservation.run_counted = False
    db.commit()
    return len(stale)


def current_status(db: Session, scope: QuotaScope, window_kind: str = "day") -> dict[str, Any] | None:
    """当前窗口的配额状态（给只读接口用）。"""
    quota = resolve_quota(db, scope, window_kind)
    if quota is None:
        return None
    start, end = window_bounds(window_kind)
    ledger = db.scalar(
        select(QuotaLedger).where(
            QuotaLedger.scope_type == quota.scope_type,
            QuotaLedger.scope_id == quota.scope_id,
            QuotaLedger.window_kind == quota.window_kind,
            QuotaLedger.window_start == start,
        )
    )
    consumed = ledger.consumed_tokens if ledger is not None else 0
    reserved = ledger.reserved_tokens if ledger is not None else 0
    consumed_runs = ledger.consumed_runs if ledger is not None else 0
    if ledger is not None and _redis_enabled():
        from app.services.usage_reporting import quota_redis

        try:
            data = quota_redis.read(_redis_key(ledger))
            consumed = data["consumed_tokens"]
            reserved = data["reserved_tokens"]
            consumed_runs = data["consumed_runs"]
        except Exception:  # noqa: BLE001 - status falls back to the durable DB ledger
            logger.warning("redis quota status read failed", exc_info=True)
    return {
        "scope_type": quota.scope_type,
        "scope_id": quota.scope_id,
        "window_kind": quota.window_kind,
        "limit_tokens": quota.limit_tokens,
        "limit_runs": quota.limit_runs,
        "consumed_tokens": consumed,
        "reserved_tokens": reserved,
        "used_tokens": consumed + reserved,
        "consumed_runs": consumed_runs,
        "source": quota.source,
        "window_start": start.isoformat(),
        "resets_at": end.isoformat(),
    }


async def reclaim_loop() -> None:
    """后台回收循环：定期释放过期预留。"""
    import asyncio

    interval = max(1.0, settings.quota_reclaim_tick_seconds)
    while True:
        try:
            await asyncio.sleep(interval)
            released = drain_expired_reservations()
            if released:
                logger.info("expired quota reservations reclaimed", extra={"fields": {"count": released}})
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("quota reclaim tick failed")

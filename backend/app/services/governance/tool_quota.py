"""按工具调用次数的配额。

## 为什么单独一条账

token 配额回答「这次运行花了多少模型预算」，它看不见「一个 Agent 一轮里调了
多少次工具」——一个只需要 `read` 的 Agent 也可能被提示词诱导去暴力调用某个工具。
工具配额把「调用次数」单独计数，按 key → agent → tenant → global 回退，
并且可以只针对某个工具（`tool_name`）或该作用域下全部工具（`*`）。

## 并发与幂等

- 扣减用**带条件的原子 UPDATE**：`consumed_calls < limit_calls` 才加一，
  受影响行数为 0 即超限；两个并发调用不会都读到「还有一次」。
- 每个调用按 `(invocation_id, usage_id)` 记一条凭证。HITL 审批通过后的重放
  会复用同一个 invocation id，因此不会重复扣——「一次逻辑调用只算一次」。
- 一个调用可能同时受小时窗与天窗约束，所以可能扣多行；中途某一行失败时
  把已经扣掉的行补回去，再抛 429，避免失败请求白占额度。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.tenancy import current_tenant
from app.models.entities import ToolQuotaCharge, ToolQuotaLimit, ToolQuotaUsage
from app.services.usage_reporting.quota import QuotaScope, window_bounds

logger = logging.getLogger(__name__)

WILDCARD = "*"


@dataclass(frozen=True)
class EffectiveToolQuota:
    scope_type: str
    scope_id: str
    tool_name: str
    window_kind: str
    limit_calls: int
    source: str


@dataclass(frozen=True)
class ToolQuotaChargeResult:
    # True 表示这次调用之前已经扣过（审批重放），本次没有新增扣减
    already_charged: bool
    consumed: list[tuple[str, str, int]]  # (window_kind, scope_type, 已用次数)


def _env_default(scope_type: str) -> int:
    return {
        "key": settings.tool_quota_key_daily_calls,
        "agent": settings.tool_quota_agent_daily_calls,
        "tenant": settings.tool_quota_tenant_daily_calls,
        "global": settings.tool_quota_global_daily_calls,
    }.get(scope_type, 0)


def resolve_limits(
    db: Session, scope: QuotaScope, tool_name: str
) -> list[EffectiveToolQuota]:
    """找出这次调用适用的全部窗口限额。

    逐级回退 key → agent → tenant → global，**先命中先用**（与 token 配额一致）。
    同一作用域内，具体工具的规则覆盖 `*`；不同窗口（小时/天/月）各自独立生效。
    """
    for scope_type, scope_id in scope.chain():
        rows = db.scalars(
            select(ToolQuotaLimit).where(
                ToolQuotaLimit.scope_type == scope_type,
                ToolQuotaLimit.scope_id == scope_id,
                ToolQuotaLimit.enabled.is_(True),
                ToolQuotaLimit.tool_name.in_((tool_name, WILDCARD)),
            )
        ).all()
        if rows:
            # 先放通配，再让具体工具覆盖同窗口的通配规则
            by_window: dict[str, ToolQuotaLimit] = {}
            for row in rows:
                if row.tool_name == WILDCARD:
                    by_window[row.window_kind] = row
            for row in rows:
                if row.tool_name != WILDCARD:
                    by_window[row.window_kind] = row
            return [
                EffectiveToolQuota(
                    scope_type=scope_type,
                    scope_id=scope_id,
                    tool_name=row.tool_name,
                    window_kind=row.window_kind,
                    limit_calls=row.limit_calls,
                    source="db",
                )
                for row in by_window.values()
                if row.limit_calls > 0
            ]
        fallback = _env_default(scope_type)
        if fallback > 0:
            return [
                EffectiveToolQuota(
                    scope_type=scope_type,
                    scope_id=scope_id,
                    tool_name=WILDCARD,
                    window_kind="day",
                    limit_calls=fallback,
                    source="env",
                )
            ]
    return []


def _get_or_create_usage(
    db: Session, quota: EffectiveToolQuota, window_start: datetime
) -> ToolQuotaUsage:
    usage = db.scalar(
        select(ToolQuotaUsage).where(
            ToolQuotaUsage.scope_type == quota.scope_type,
            ToolQuotaUsage.scope_id == quota.scope_id,
            ToolQuotaUsage.tool_name == quota.tool_name,
            ToolQuotaUsage.window_kind == quota.window_kind,
            ToolQuotaUsage.window_start == window_start,
        )
    )
    if usage is not None:
        return usage
    usage = ToolQuotaUsage(
        scope_type=quota.scope_type,
        scope_id=quota.scope_id,
        tool_name=quota.tool_name,
        window_kind=quota.window_kind,
        window_start=window_start,
    )
    try:
        with db.begin_nested():
            db.add(usage)
            db.flush()
    except IntegrityError:
        existing = db.scalar(
            select(ToolQuotaUsage).where(
                ToolQuotaUsage.scope_type == quota.scope_type,
                ToolQuotaUsage.scope_id == quota.scope_id,
                ToolQuotaUsage.tool_name == quota.tool_name,
                ToolQuotaUsage.window_kind == quota.window_kind,
                ToolQuotaUsage.window_start == window_start,
            )
        )
        if existing is None:
            raise
        return existing
    return usage


def _already_charged(db: Session, invocation_id: str) -> bool:
    return (
        db.scalar(
            select(ToolQuotaCharge.id)
            .where(ToolQuotaCharge.invocation_id == invocation_id)
            .limit(1)
        )
        is not None
    )


def charge(
    db: Session,
    scope: QuotaScope,
    *,
    tool_name: str,
    invocation_id: str,
) -> ToolQuotaChargeResult | None:
    """为一次即将执行的工具调用扣减额度。None 表示不受配额限制。

    **不提交**：随工具网关自己的事务一起提交（网关在每个出口都 commit）。
    超限时抛 `AppError(QUOTA_EXCEEDED)`，状态码 429。
    """
    if not settings.tool_quota_enabled:
        return None

    limits = resolve_limits(db, scope, tool_name)
    if not limits:
        return None

    if _already_charged(db, invocation_id):
        return ToolQuotaChargeResult(already_charged=True, consumed=[])

    tenant = current_tenant()
    charged: list[tuple[ToolQuotaUsage, EffectiveToolQuota, datetime]] = []

    def _rollback_charges() -> None:
        for usage, _quota, _start in charged:
            db.execute(
                update(ToolQuotaUsage)
                .where(
                    ToolQuotaUsage.id == usage.id,
                    ToolQuotaUsage.tenant_id == tenant,
                    ToolQuotaUsage.consumed_calls > 0,
                )
                .values(consumed_calls=ToolQuotaUsage.consumed_calls - 1)
                .execution_options(synchronize_session=False)
            )

    for quota in limits:
        start, end = window_bounds(quota.window_kind)
        usage = _get_or_create_usage(db, quota, start)
        result = db.execute(
            update(ToolQuotaUsage)
            .where(
                ToolQuotaUsage.id == usage.id,
                ToolQuotaUsage.tenant_id == tenant,
                ToolQuotaUsage.consumed_calls + 1 <= quota.limit_calls,
            )
            .values(consumed_calls=ToolQuotaUsage.consumed_calls + 1)
            .execution_options(synchronize_session=False)
        )
        if result.rowcount == 0:
            _rollback_charges()
            consumed = db.scalar(
                select(ToolQuotaUsage.consumed_calls).where(ToolQuotaUsage.id == usage.id)
            )
            raise AppError(
                ErrorCode.QUOTA_EXCEEDED,
                (
                    f"工具调用配额已用尽：{tool_name} 在 {quota.window_kind} 窗口"
                    f"最多 {quota.limit_calls} 次"
                ),
                status_code=429,
                details={
                    "tool_name": tool_name,
                    "limit_calls": quota.limit_calls,
                    "used_calls": int(consumed or 0),
                    "window_kind": quota.window_kind,
                    "scope_type": quota.scope_type,
                    "resets_at": end.isoformat(),
                },
                headers={"Retry-After": "60"},
            )
        charged.append((usage, quota, start))

    for usage, _quota, _start in charged:
        db.add(
            ToolQuotaCharge(
                invocation_id=invocation_id,
                usage_id=usage.id,
            )
        )
    db.flush()
    return ToolQuotaChargeResult(
        already_charged=False,
        consumed=[
            (quota.window_kind, quota.scope_type, _read_consumed(db, usage))
            for usage, quota, _start in charged
        ],
    )


def _read_consumed(db: Session, usage: ToolQuotaUsage) -> int:
    value = db.scalar(
        select(ToolQuotaUsage.consumed_calls).where(ToolQuotaUsage.id == usage.id)
    )
    return int(value or 0)


def current_status(
    db: Session, scope: QuotaScope, tool_name: str
) -> list[dict[str, object]]:
    """当前各窗口的用量（给只读接口用）。"""
    result: list[dict[str, object]] = []
    for quota in resolve_limits(db, scope, tool_name):
        start, end = window_bounds(quota.window_kind)
        usage = db.scalar(
            select(ToolQuotaUsage).where(
                ToolQuotaUsage.scope_type == quota.scope_type,
                ToolQuotaUsage.scope_id == quota.scope_id,
                ToolQuotaUsage.tool_name == quota.tool_name,
                ToolQuotaUsage.window_kind == quota.window_kind,
                ToolQuotaUsage.window_start == start,
            )
        )
        result.append(
            {
                "tool_name": tool_name,
                "scope_type": quota.scope_type,
                "scope_id": quota.scope_id,
                "window_kind": quota.window_kind,
                "limit_calls": quota.limit_calls,
                "consumed_calls": int(usage.consumed_calls) if usage is not None else 0,
                "resets_at": end.isoformat(),
                "source": quota.source,
            }
        )
    return result

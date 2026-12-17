"""用量报表：总量、按时间桶的序列、按维度分解。

只读接口，任何能读运行记录的调用方都能看。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.api.contracts import ResponsesSpec
from app.api.deps import get_principal, require_permission
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, Principal
from app.db.session import get_db
from app.schemas.dto import (
    ErrorEnvelope,
    PlatformUsageRead,
    QuotaStatusRead,
    UsageBreakdownRead,
    UsageBucketRead,
    UsageOverviewRead,
)
from app.services.usage_reporting import usage
from app.services.usage_reporting.quota import QuotaScope, current_status
from app.services.usage_reporting.usage import BUCKETS, DIMENSIONS, MAX_DAYS
from app.services.usage_reporting.usage_xlsx import XLSX_MEDIA_TYPE, build_usage_xlsx

_ERRORS: ResponsesSpec = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
}

router = APIRouter(prefix="/api/v1", tags=["usage"], dependencies=[Depends(get_principal)])


def _bucket_read(item: usage.UsageBucket) -> UsageBucketRead:
    return UsageBucketRead(
        key=item.key,
        runs=item.runs,
        succeeded=item.succeeded,
        failed=item.failed,
        running=item.running,
        tool_calls=item.tool_calls,
        prompt_chars=item.prompt_chars,
        answer_chars=item.answer_chars,
        errors=item.errors,
        avg_duration_ms=item.avg_duration_ms,
        prompt_tokens=item.prompt_tokens,
        completion_tokens=item.completion_tokens,
        runs_with_usage=item.runs_with_usage,
        usage_coverage=item.usage_coverage,
        cost_micros=item.cost_micros,
        runs_with_cost=item.runs_with_cost,
        cost_coverage=item.cost_coverage,
        currency=settings.model_price_currency,
    )


@router.get("/usage/overview", response_model=UsageOverviewRead, responses=_ERRORS)
def overview(
    days: int = Query(30, ge=1, le=MAX_DAYS),
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """窗口内的总量指标。"""
    total = usage.overview(db, days=days)
    agents, models, tools = usage.active_dimensions(db, days=days)
    return UsageOverviewRead(
        days=days,
        runs=total.runs,
        succeeded=total.succeeded,
        failed=total.failed,
        running=total.running,
        tool_calls=total.tool_calls,
        prompt_chars=total.prompt_chars,
        answer_chars=total.answer_chars,
        errors=total.errors,
        avg_duration_ms=total.avg_duration_ms,
        prompt_tokens=total.prompt_tokens,
        completion_tokens=total.completion_tokens,
        runs_with_usage=total.runs_with_usage,
        usage_coverage=total.usage_coverage,
        cost_micros=total.cost_micros,
        runs_with_cost=total.runs_with_cost,
        cost_coverage=total.cost_coverage,
        currency=settings.model_price_currency,
        agents=agents,
        models=models,
        tools=tools,
        daily_run_quota=settings.daily_run_quota,
    )


@router.get("/usage/timeline", response_model=list[UsageBucketRead], responses=_ERRORS)
def timeline(
    days: int = Query(30, ge=1, le=MAX_DAYS),
    bucket: str = Query("day"),
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """按时间桶的序列；没有数据的天也会出现（补零），方便直接画折线。"""
    return [_bucket_read(item) for item in _timeline(db, days=days, bucket=bucket)]


def _timeline(db: Session, *, days: int, bucket: str) -> list[usage.UsageBucket]:
    if bucket not in BUCKETS:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"bucket 只能是 {'/'.join(BUCKETS)}",
            status_code=422,
        )
    return usage.timeline(db, days=days, bucket=bucket)


@router.get(
    "/usage/export",
    response_class=Response,
    responses={
        **_ERRORS,
        200: {"content": {XLSX_MEDIA_TYPE: {"schema": {"type": "string", "format": "binary"}}}},
    },
)
def export_usage(
    days: int = Query(30, ge=1, le=MAX_DAYS),
    bucket: str = Query("day"),
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """导出当前租户的用量时间序列。"""
    return Response(
        build_usage_xlsx(
            _timeline(db, days=days, bucket=bucket),
            currency=settings.model_price_currency,
        ),
        media_type=XLSX_MEDIA_TYPE,
        headers={"Content-Disposition": f'attachment; filename="usage-{bucket}-{days}d.xlsx"'},
    )


@router.get("/usage/quota", response_model=QuotaStatusRead | None, responses=_ERRORS)
def quota(
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """当前调用方实际适用的配额。

    作用域回退是 key → user → agent → tenant → global：没有 key 的内部调用
    （定时任务、记忆提炼）会落到 user / agent / 租户配额上，而不是「无配额放行」。
    """
    scope = QuotaScope(key_id=principal.key_id, user_id=principal.user_id, tenant_id=principal.tenant_id)
    return current_status(db, scope)


@router.get("/usage/breakdown", response_model=list[UsageBreakdownRead], responses=_ERRORS)
def breakdown(
    days: int = Query(30, ge=1, le=MAX_DAYS),
    dimension: str = Query("agent"),
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """按 Agent / 模型 / 工具分解。"""
    if dimension not in DIMENSIONS:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"dimension 只能是 {'/'.join(DIMENSIONS)}",
            status_code=422,
        )
    items = usage.breakdown(db, days=days, dimension=dimension)

    labels: dict[str, str] = {}
    if dimension == "agent":
        ids = {item.key for item in items if not item.key.startswith("(")}
        labels = usage.agent_labels(db, ids)

    return [
        UsageBreakdownRead(
            **_bucket_read(item).model_dump(),
            label=labels.get(item.key, item.key),
        )
        for item in items
    ]


def _sum_buckets(items: list[usage.UsageBucket]) -> usage.UsageBucket:
    """把多个租户的桶加起来，作为平台视角的合计。"""
    total = usage.UsageBucket(key="total")
    for item in items:
        total.runs += item.runs
        total.succeeded += item.succeeded
        total.failed += item.failed
        total.running += item.running
        total.tool_calls += item.tool_calls
        total.prompt_chars += item.prompt_chars
        total.answer_chars += item.answer_chars
        total.errors += item.errors
        total.duration_total_ms += item.duration_total_ms
        total.duration_count += item.duration_count
        total.prompt_tokens += item.prompt_tokens
        total.completion_tokens += item.completion_tokens
        total.runs_with_usage += item.runs_with_usage
        total.cost_micros += item.cost_micros
        total.runs_with_cost += item.runs_with_cost
    return total


@router.get("/usage/platform", response_model=PlatformUsageRead, responses=_ERRORS)
def platform_usage(
    days: int = Query(30, ge=1, le=MAX_DAYS),
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """跨租户用量与金额，只有**平台超管**能看。

    这是一条「绕过租户隔离」的读接口，所以权限判断也刻意写成两道：
    先要 admin 角色（`READ` 之外还要求角色本身），再要 `is_platform_admin`——
    普通租户管理员即使有全部权限，也看不到别的租户。
    """
    if not principal.platform_admin or principal.role != "admin":
        raise AppError(
            ErrorCode.FORBIDDEN,
            "需要平台超管权限（is_platform_admin）才能查看跨租户用量",
            status_code=403,
        )

    items = usage.platform_breakdown(db, days=days)
    names = usage.tenant_names(db, {item.key for item in items})
    total = _sum_buckets(items)
    agents, models, tools = usage.active_dimensions(db, days=days)
    total_row = UsageOverviewRead(
        **_bucket_read(total).model_dump(exclude={"key"}),
        agents=agents,
        models=models,
        tools=tools,
        daily_run_quota=settings.daily_run_quota,
        days=days,
    )
    return PlatformUsageRead(
        days=days,
        currency=settings.model_price_currency,
        tenants=[
            UsageBreakdownRead(
                **_bucket_read(item).model_dump(),
                label=names.get(item.key, item.key),
            )
            for item in items
        ],
        total=total_row,
    )

"""用量报表：总量、按时间桶的序列、按维度分解。

只读接口，任何能读运行记录的调用方都能看。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.orm import Session

from app.api.deps import get_principal, require_permission
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, Principal
from app.db.session import get_db
from app.schemas.dto import (
    ErrorEnvelope,
    UsageBreakdownRead,
    UsageBucketRead,
    UsageOverviewRead,
)
from app.services import usage, usage_export
from app.services.usage import BUCKETS, DIMENSIONS, MAX_DAYS
from app.services.xlsx_writer import write_xlsx

_ERRORS = {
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
    if bucket not in BUCKETS:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"bucket 只能是 {'/'.join(BUCKETS)}",
            status_code=422,
        )
    return [_bucket_read(item) for item in usage.timeline(db, days=days, bucket=bucket)]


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


XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@router.get(
    "/usage/export.xlsx",
    response_class=Response,
    responses=_ERRORS,
    summary="把用量报表导出成 xlsx",
)
def export_xlsx(
    days: int = Query(30, ge=1, le=MAX_DAYS),
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """导出当前窗口的用量报表。

    口径与 `/usage/overview`、`/usage/timeline`、`/usage/breakdown` 完全一致：
    同样的窗口、同样的聚合。导出的每个维度各占一张工作表——不同维度的列含义
    不同（工具维度没有 prompt/answer 字符数），合成一张会让部分列没有意义。

    token 相关的列名带「仅已上报」，并与「上报覆盖率」一起出现：只给 token 合计
    会让人以为窗口内总共只用了这些 token，而没上报的运行根本没算进去。
    """
    generated_at = usage.now_utc()
    sheets = usage_export.build_sheets(db, days=days, generated_at=generated_at)
    body = write_xlsx(sheets)
    # 文件名只用 ASCII：Content-Disposition 里的非 ASCII 在部分客户端上会乱码
    filename = f"usage-{days}d-{generated_at.strftime('%Y%m%d')}.xlsx"
    return Response(
        content=body,
        media_type=XLSX_MEDIA_TYPE,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )

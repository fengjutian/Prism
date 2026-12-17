"""AI 网关的只读视图与配额上限管理。

**为什么这些接口要 `write:tools`**：它们暴露的是基础设施细节
（上游地址、路由规则、熔断状态）。能读这些的人本来就能改工具注册表，
两者是同一档权限。反过来，没有写权限的人**看不到**上游清单——
不是把 base_url 藏起来，是整个接口都不给进。
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.contracts import ResponsesSpec
from app.api.deps import get_principal, require_permission
from app.core.errors import AppError, ErrorCode
from app.core.security import WRITE_TOOLS, Principal
from app.db.session import get_db
from app.models.entities import QuotaLimit, ToolQuotaLimit, now_utc
from app.schemas.dto import (
    ErrorEnvelope,
    GatewayFallbackRead,
    GatewayMatchedRead,
    GatewayProviderRead,
    GatewayProvidersRead,
    GatewayRouteRead,
    QuotaLimitCreate,
    QuotaLimitRead,
    ToolQuotaLimitCreate,
    ToolQuotaLimitRead,
    ToolQuotaStatusRead,
)
from app.services.governance.tool_quota import current_status as tool_quota_status
from app.services.model_providers.circuit import get_circuit_breaker
from app.services.model_providers.registry import get_registry
from app.services.usage_reporting.quota import QuotaScope, current_status

logger = logging.getLogger(__name__)

_ERRORS: ResponsesSpec = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    404: {"model": ErrorEnvelope, "description": "资源不存在"},
    409: {"model": ErrorEnvelope, "description": "状态冲突"},
    422: {"model": ErrorEnvelope, "description": "参数不合法"},
}

router = APIRouter(prefix="/api/v1", tags=["gateway"], dependencies=[Depends(get_principal)])


@router.get("/gateway/providers", response_model=GatewayProvidersRead, responses=_ERRORS)
def providers(
    model: str | None = Query(None, description="给一个逻辑模型 id，看它会打到哪个上游"),
    _principal: Principal = Depends(require_permission(WRITE_TOOLS)),
):
    """上游清单、路由规则、熔断状态。

    `model` 给了就顺带返回命中结果（哪条规则命中、真实模型名是什么）。
    """
    registry = get_registry()
    breaker = get_circuit_breaker()

    provider_items = [
        GatewayProviderRead(
            id=spec.id,
            kind=spec.kind,
            base_url=spec.base_url,
            api_key=None if spec.id.startswith("local:") else spec.masked().get("api_key"),
            timeout_seconds=spec.timeout_seconds,
            default_model=spec.default_model,
            legacy=spec.legacy,
        )
        for spec in registry.provider_specs()
    ]
    route_items = [
        GatewayRouteRead(
            match=route.match,
            provider=route.provider,
            model=route.model,
            fallbacks=[GatewayFallbackRead(provider=fb.provider, model=fb.model) for fb in route.fallbacks],
        )
        for route in registry.routes()
    ]

    matched = None
    if model:
        candidates = registry.candidates(model)
        if candidates:
            head = candidates[0]
            matched = GatewayMatchedRead(
                model=model,
                provider=head.provider_id,
                upstream_model=head.upstream_model,
                fallbacks=[
                    GatewayFallbackRead(provider=item.provider_id, model=item.upstream_model)
                    for item in candidates[1:]
                ],
            )

    return GatewayProvidersRead(
        providers=provider_items,
        routes=route_items,
        circuits=breaker.snapshot(),
        matched=matched,
    )


@router.get("/gateway/quota/limits", response_model=list[QuotaLimitRead], responses=_ERRORS)
def list_quota_limits(
    _principal: Principal = Depends(require_permission(WRITE_TOOLS)),
    db: Session = Depends(get_db),
):
    """本租户的配额上限清单。"""
    rows = db.scalars(
        select(QuotaLimit).order_by(QuotaLimit.scope_type, QuotaLimit.scope_id, QuotaLimit.window_kind)
    ).all()
    return [
        QuotaLimitRead(
            id=row.id,
            scope_type=row.scope_type,
            scope_id=row.scope_id,
            window_kind=row.window_kind,
            limit_tokens=row.limit_tokens,
            limit_runs=row.limit_runs,
            created_at=row.created_at,
        )
        for row in rows
    ]


@router.post(
    "/gateway/quota/limits",
    response_model=QuotaLimitRead,
    status_code=status.HTTP_201_CREATED,
    responses=_ERRORS,
)
def upsert_quota_limit(
    payload: QuotaLimitCreate,
    _principal: Principal = Depends(require_permission(WRITE_TOOLS)),
    db: Session = Depends(get_db),
):
    """创建或覆盖一条配额上限。

    同一个 (scope_type, scope_id, window_kind) 只有一条：重复提交是覆盖。
    """
    scope_id = payload.scope_id
    if payload.scope_type == "global":
        scope_id = ""
    if payload.scope_type != "global" and not scope_id:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "只有 global 作用域可以省略 scope_id",
            status_code=422,
        )

    row = db.scalar(
        select(QuotaLimit).where(
            QuotaLimit.scope_type == payload.scope_type,
            QuotaLimit.scope_id == scope_id,
            QuotaLimit.window_kind == payload.window_kind,
        )
    )
    if row is None:
        row = QuotaLimit(
            scope_type=payload.scope_type,
            scope_id=scope_id,
            window_kind=payload.window_kind,
        )
        db.add(row)
    row.limit_tokens = payload.limit_tokens
    row.limit_runs = payload.limit_runs
    row.updated_at = now_utc()
    db.commit()
    db.refresh(row)
    logger.info(
        "quota limit upserted",
        extra={
            "fields": {
                "scope_type": row.scope_type,
                "scope_id": row.scope_id,
                "window_kind": row.window_kind,
                "limit_tokens": row.limit_tokens,
            }
        },
    )
    return QuotaLimitRead(
        id=row.id,
        scope_type=row.scope_type,
        scope_id=row.scope_id,
        window_kind=row.window_kind,
        limit_tokens=row.limit_tokens,
        limit_runs=row.limit_runs,
        created_at=row.created_at,
    )


@router.delete(
    "/gateway/quota/limits/{limit_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=_ERRORS,
)
def delete_quota_limit(
    limit_id: str,
    _principal: Principal = Depends(require_permission(WRITE_TOOLS)),
    db: Session = Depends(get_db),
):
    """删掉一条配额上限（回到「不限」）。"""
    row = db.get(QuotaLimit, limit_id)
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND, "配额上限不存在", status_code=404)
    db.delete(row)
    db.commit()
    return None


@router.get("/gateway/quota", responses=_ERRORS)
def quota_status(
    _principal: Principal = Depends(require_permission(WRITE_TOOLS)),
    db: Session = Depends(get_db),
):
    """当前调用方实际适用的配额（key → user → agent → tenant → global 回退后的结果）。"""
    scope = QuotaScope(
        key_id=_principal.key_id,
        user_id=_principal.user_id,
        tenant_id=_principal.tenant_id,
    )
    return current_status(db, scope)


# ---------------------------------------------------------------------------
# 按工具调用次数配额
# ---------------------------------------------------------------------------


@router.get(
    "/gateway/tool-quota/limits",
    response_model=list[ToolQuotaLimitRead],
    responses=_ERRORS,
)
def list_tool_quota_limits(
    _principal: Principal = Depends(require_permission(WRITE_TOOLS)),
    db: Session = Depends(get_db),
):
    """本租户的工具调用次数上限清单。"""
    rows = db.scalars(
        select(ToolQuotaLimit).order_by(
            ToolQuotaLimit.scope_type,
            ToolQuotaLimit.scope_id,
            ToolQuotaLimit.tool_name,
            ToolQuotaLimit.window_kind,
        )
    ).all()
    return rows


@router.post(
    "/gateway/tool-quota/limits",
    response_model=ToolQuotaLimitRead,
    status_code=status.HTTP_201_CREATED,
    responses=_ERRORS,
)
def upsert_tool_quota_limit(
    payload: ToolQuotaLimitCreate,
    _principal: Principal = Depends(require_permission(WRITE_TOOLS)),
    db: Session = Depends(get_db),
):
    """创建或覆盖一条工具调用上限。

    唯一键是 (scope_type, scope_id, tool_name, window_kind)：重复提交是覆盖。
    """
    scope_id = payload.scope_id
    if payload.scope_type == "global":
        scope_id = ""
    if payload.scope_type != "global" and not scope_id:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "只有 global 作用域可以省略 scope_id",
            status_code=422,
        )

    row = db.scalar(
        select(ToolQuotaLimit).where(
            ToolQuotaLimit.scope_type == payload.scope_type,
            ToolQuotaLimit.scope_id == scope_id,
            ToolQuotaLimit.tool_name == payload.tool_name,
            ToolQuotaLimit.window_kind == payload.window_kind,
        )
    )
    if row is None:
        row = ToolQuotaLimit(
            scope_type=payload.scope_type,
            scope_id=scope_id,
            tool_name=payload.tool_name,
            window_kind=payload.window_kind,
        )
        db.add(row)
    row.limit_calls = payload.limit_calls
    row.enabled = payload.enabled
    row.updated_at = now_utc()
    db.commit()
    db.refresh(row)
    logger.info(
        "tool quota limit upserted",
        extra={
            "fields": {
                "scope_type": row.scope_type,
                "scope_id": row.scope_id,
                "tool_name": row.tool_name,
                "window_kind": row.window_kind,
                "limit_calls": row.limit_calls,
            }
        },
    )
    return row


@router.delete(
    "/gateway/tool-quota/limits/{limit_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=_ERRORS,
)
def delete_tool_quota_limit(
    limit_id: str,
    _principal: Principal = Depends(require_permission(WRITE_TOOLS)),
    db: Session = Depends(get_db),
):
    row = db.get(ToolQuotaLimit, limit_id)
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND, "工具配额上限不存在", status_code=404)
    db.delete(row)
    db.commit()
    return None


@router.get(
    "/gateway/tool-quota",
    response_model=list[ToolQuotaStatusRead],
    responses=_ERRORS,
)
def tool_quota_status_route(
    tool_name: str = Query("*", description="具体工具名；* 表示该作用域下所有工具"),
    _principal: Principal = Depends(require_permission(WRITE_TOOLS)),
    db: Session = Depends(get_db),
):
    """当前调用方在某个工具上的用量（各窗口分别返回）。"""
    scope = QuotaScope(key_id=_principal.key_id, user_id=_principal.user_id, tenant_id=_principal.tenant_id)
    return tool_quota_status(db, scope, tool_name)

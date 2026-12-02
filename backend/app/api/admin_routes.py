"""平台超管控制台：跨租户的租户、成员、密钥与审计视图。

所有端点都要求**平台超管**——`is_platform_admin` 标记 **且** 角色为 admin。
这道门统一走 `app/api/deps.py` 的 `require_platform_admin`，不在每个端点各写一遍。

跨租户读的具体做法见 `app/services/admin.py` 的模块说明：
`Tenant` 天然跨租户，其余 TenantScoped 表必须显式带
`.execution_options(**{INCLUDE_ALL_TENANTS: True})`。
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import get_db, principal_actor, require_platform_admin
from app.core.errors import AppError, ErrorCode
from app.core.security import Principal
from app.schemas.dto import (
    AdminApiKeyRead,
    AdminMemberRead,
    AdminOverview,
    AdminTenantRead,
    AuditLogRead,
    ErrorEnvelope,
    Page,
)
from app.services.admin import STATUS_DISABLED, AdminService, TenantSummary
from app.services.audit import AuditService

_ERRORS = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "不是平台超管"},
    404: {"model": ErrorEnvelope, "description": "资源不存在"},
    409: {"model": ErrorEnvelope, "description": "与当前状态冲突"},
    422: {"model": ErrorEnvelope, "description": "参数非法"},
}

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200

router = APIRouter(prefix="/api/v1/admin", tags=["admin"])


class AdminTenantUpdate(BaseModel):
    """改租户状态。body 里只有 `status` 一个字段。

    这里**故意**只放 status：平台超管能停用一个租户，但不该顺手改它的名字或 id。
    """

    status: Literal["active", "disabled"]


def _tenant_read(summary: TenantSummary) -> AdminTenantRead:
    """把租户 + 计数转成 DTO。"""
    tenant = summary.tenant
    return AdminTenantRead(
        id=tenant.id,
        name=tenant.name,
        status=tenant.status,
        created_at=tenant.created_at,
        updated_at=tenant.updated_at,
        member_count=summary.member_count,
        api_key_count=summary.api_key_count,
    )


@router.get("/overview", response_model=AdminOverview, responses=_ERRORS)
def admin_overview(
    principal: Principal = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    """平台级计数（跨租户）：租户、密钥、成员、工具、运行、产物、审计。"""
    return AdminOverview(**AdminService(db).overview())


@router.get("/tenants", response_model=list[AdminTenantRead], responses=_ERRORS)
def admin_tenants(
    principal: Principal = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    """全部租户 + 每个租户的成员数与密钥数。"""
    return [_tenant_read(summary) for summary in AdminService(db).tenants()]


@router.get(
    "/tenants/{tenant_id}/members",
    response_model=list[AdminMemberRead],
    responses=_ERRORS,
)
def admin_tenant_members(
    tenant_id: str,
    principal: Principal = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    """某个租户的成员（跨租户读）。"""
    return [
        AdminMemberRead(
            id=member.id,
            tenant_id=member.tenant_id,
            subject=member.subject,
            role=member.role,
            created_at=member.created_at,
        )
        for member in AdminService(db).members(tenant_id)
    ]


@router.get(
    "/tenants/{tenant_id}/api-keys",
    response_model=list[AdminApiKeyRead],
    responses=_ERRORS,
)
def admin_tenant_api_keys(
    tenant_id: str,
    principal: Principal = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    """某个租户的密钥（跨租户读）。

    只返回摘要与前缀：**明文不存在**，库里只有 SHA-256 摘要，DTO 里也没有摘要字段。
    """
    return [
        AdminApiKeyRead(
            id=key.id,
            name=key.name,
            tenant_id=key.tenant_id,
            role=key.role,
            enabled=key.enabled,
            is_platform_admin=key.is_platform_admin,
            key_prefix=key.key_prefix,
            created_at=key.created_at,
            last_used_at=key.last_used_at,
        )
        for key in AdminService(db).api_keys(tenant_id)
    ]


@router.patch("/tenants/{tenant_id}", response_model=AdminTenantRead, responses=_ERRORS)
def admin_update_tenant(
    tenant_id: str,
    payload: AdminTenantUpdate,
    principal: Principal = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    """启用/停用租户。**会写审计**。

    不许停用**当前超管自己所在的租户**：那会把所有人锁在外面，
    连想把它改回来的人都进不去。
    """
    if payload.status == STATUS_DISABLED and tenant_id == principal.tenant_id:
        raise AppError(
            ErrorCode.CONFLICT,
            "不能停用当前超管自己所在的租户：这会让所有管理员失去访问入口",
            status_code=409,
        )

    service = AdminService(db)
    tenant, before = service.set_tenant_status(tenant_id, payload.status)
    AuditService(db).record(
        action="admin.tenant.status_changed",
        actor=principal_actor(principal),
        resource=f"tenant:{tenant_id}",
        decision="allow",
        reason=f"租户状态 {before} → {payload.status}",
        detail={"tenant_id": tenant_id, "from": before, "to": payload.status},
    )
    # 状态变更与审计记录在同一次事务里提交，避免「改了但没记」。
    db.commit()
    db.refresh(tenant)
    return _tenant_read(service.tenant_detail(tenant_id))


@router.get("/audit-logs", response_model=Page[AuditLogRead], responses=_ERRORS)
def admin_audit_logs(
    limit: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    offset: int = Query(0, ge=0),
    principal: Principal = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    """跨租户审计日志，按时间倒序。"""
    items, total = AdminService(db).audit_logs(limit=limit, offset=offset)
    return Page[AuditLogRead](
        items=list(items),
        total=total,
        limit=limit,
        offset=offset,
    )

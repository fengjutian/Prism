"""平台超管控制台：跨租户的租户、成员、密钥与审计视图。

所有端点都要求**平台超管**——`is_platform_admin` 标记 **且** 角色为 admin。
这道门统一走 `app/api/deps.py` 的 `require_platform_admin`，不在每个端点各写一遍。

跨租户读的具体做法见 `app/services/operations/admin.py` 的模块说明：
`Tenant` 天然跨租户，其余 TenantScoped 表必须显式带
`.execution_options(**{INCLUDE_ALL_TENANTS: True})`。
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.contracts import ResponsesSpec
from app.api.deps import get_db, principal_actor, require_platform_admin
from app.core.errors import AppError, ErrorCode
from app.core.security import Principal
from app.schemas.dto import (
    AdminApiKeyRead,
    AdminApiKeyRebind,
    AdminMemberRead,
    AdminOverview,
    AdminTenantRead,
    AdminUserRead,
    AuditLogRead,
    ErrorEnvelope,
    Page,
)
from app.services.audit.service import AuditService
from app.services.identity.api_keys import ApiKeyService
from app.services.identity.users import UserService
from app.services.operations.admin import STATUS_DISABLED, AdminService, TenantSummary

_ERRORS: ResponsesSpec = {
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


def _api_key_read(key, users: dict) -> AdminApiKeyRead:
    """把密钥转成 DTO，并展开它绑到了谁。

    `users` 是 user_id → User 的映射；没绑（或人不在本租户）就留空，
    不报错——管理面要能看见「一把没绑人的密钥」。
    """
    user = users.get(key.user_id) if key.user_id else None
    return AdminApiKeyRead(
        id=key.id,
        name=key.name,
        tenant_id=key.tenant_id,
        role=key.role,
        enabled=key.enabled,
        is_platform_admin=key.is_platform_admin,
        key_prefix=key.key_prefix,
        user_id=key.user_id,
        user_subject=user.subject if user is not None else None,
        user_display_name=user.display_name if user is not None else None,
        created_at=key.created_at,
        last_used_at=key.last_used_at,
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
    """某个租户的密钥（跨租户读），含每把密钥绑到了谁。

    只返回摘要与前缀：**明文不存在**，库里只有 SHA-256 摘要，DTO 里也没有摘要字段。
    """
    keys = AdminService(db).api_keys(tenant_id)
    users = {user.id: user for user in UserService(db).list_for_tenant(tenant_id, cross_tenant=True)}
    return [_api_key_read(key, users) for key in keys]


@router.get(
    "/tenants/{tenant_id}/users",
    response_model=list[AdminUserRead],
    responses=_ERRORS,
)
def admin_tenant_users(
    tenant_id: str,
    principal: Principal = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    """某个租户里的人（跨租户读），含每人名下的密钥。

    这是「按人」的视角：同一个人名下的多把密钥在这里挂在同一条记录下。
    """
    # 租户不存在 → 404（与其它管理端点保持一致）
    AdminService(db).tenant_detail(tenant_id)
    users = UserService(db).list_for_tenant(tenant_id, cross_tenant=True)
    result: list[AdminUserRead] = []
    for user in users:
        keys = UserService(db).api_keys_for(user.id, cross_tenant=True)
        result.append(
            AdminUserRead(
                id=user.id,
                tenant_id=user.tenant_id,
                subject=user.subject,
                display_name=user.display_name,
                auth_source=user.auth_source,
                created_at=user.created_at,
                updated_at=user.updated_at,
                api_keys=[_api_key_read(key, {user.id: user}) for key in keys],
            )
        )
    return result


@router.patch(
    "/tenants/{tenant_id}/api-keys/{key_id}",
    response_model=AdminApiKeyRead,
    responses=_ERRORS,
)
def admin_rebind_api_key_user(
    tenant_id: str,
    key_id: str,
    payload: AdminApiKeyRebind,
    principal: Principal = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    """跨租户改绑：把某把密钥绑到该租户里的某个人。**会写审计**。

    只能绑到**同一个租户**里的人——跨租户搬数据是不允许的。
    """
    record = ApiKeyService(db).rebind_user(key_id, payload.user_id, tenant_id=tenant_id)
    users = {user.id: user for user in UserService(db).list_for_tenant(tenant_id, cross_tenant=True)}
    AuditService(db).record(
        action="apikey.rebind_user",
        actor=principal_actor(principal),
        resource=f"apikey:{record.key_prefix}",
        decision="allow",
        reason="改绑密钥归属的人",
        detail={"key_id": record.id, "tenant_id": tenant_id, "user_id": record.user_id},
    )
    db.commit()
    return _api_key_read(record, users)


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
        items=[AuditLogRead.model_validate(item, from_attributes=True) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )

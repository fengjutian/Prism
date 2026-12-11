"""租户与成员管理。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.contracts import ResponsesSpec
from app.api.deps import get_principal, principal_actor, require_permission
from app.api.helpers import count_rows, get_or_404
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_MEMBERS, Principal
from app.db.session import get_db
from app.models.entities import Membership, Tenant
from app.schemas.dto import (
    ErrorEnvelope,
    MembershipCreate,
    MembershipRead,
    MembershipUpdate,
    Page,
    TenantCreate,
    TenantRead,
    as_read,
)
from app.services.audit.service import AuditService
from app.services.identity.tenants import STATUS_ACTIVE, create_membership, get_tenant
from app.services.skills_catalog.builtin_skills import ensure_builtin_capabilities

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200

_ERRORS: ResponsesSpec = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    404: {"model": ErrorEnvelope, "description": "资源不存在"},
    409: {"model": ErrorEnvelope, "description": "资源冲突"},
}

router = APIRouter(prefix="/api/v1", tags=["tenants"], dependencies=[Depends(get_principal)])


def _ensure_not_last_admin(
    db: Session,
    membership: Membership,
    *,
    principal: Principal,
    action: str,
) -> None:
    """拦下「移除最后一个 admin 成员」。

    与 `services/identity/api_keys.py` 里的 `_ensure_not_last_admin` 同一口径：那边防的是
    「停用最后一把 admin **密钥**」，这边防的是「删掉/降级最后一个 admin **成员**」。
    没有这道闸，管理员可以把最后一个 admin 成员踢掉，租户里就再也没人能管成员了。

    拒绝时**先写审计再报错**：拒绝本身也要留痕（审计行不随业务数据回滚）。
    """
    if membership.role != "admin":
        return
    others = count_rows(db, Membership, Membership.role == "admin", Membership.id != membership.id)
    if others:
        return
    AuditService(db).record(
        action=action,
        actor=principal_actor(principal),
        resource=f"membership:{membership.subject}",
        decision="deny",
        reason="不能移除最后一个 admin 成员",
        detail={"subject": membership.subject, "role": membership.role},
    )
    db.commit()
    raise AppError(
        ErrorCode.CONFLICT,
        "不能移除最后一个 admin 成员：请先把另一个成员提成 admin",
        status_code=409,
    )


@router.post(
    "/tenants",
    response_model=TenantRead,
    status_code=status.HTTP_201_CREATED,
    responses=_ERRORS,
)
def create_tenant(
    payload: TenantCreate,
    principal: Principal = Depends(require_permission(WRITE_MEMBERS)),
    db: Session = Depends(get_db),
):
    if get_tenant(db, payload.id) is not None:
        raise AppError(ErrorCode.CONFLICT, f"租户 {payload.id} 已存在", status_code=409)

    tenant = Tenant(id=payload.id, name=payload.name, status=STATUS_ACTIVE)
    db.add(tenant)
    AuditService(db).record(
        action="tenant.create",
        actor=principal_actor(principal),
        resource=f"tenant:{payload.id}",
        decision="allow",
        reason="创建租户",
    )
    db.commit()
    db.refresh(tenant)
    _seed_tenant_capabilities(db, payload.id)
    return tenant


def _seed_tenant_capabilities(db: Session, tenant_id: str) -> None:
    """给新租户播种平台内置能力。

    播种要在这个租户的上下文里做：内置技能与工具是租户作用域的行，
    查「是否已存在」和写入都必须落在同一个租户，否则会串到创建者的租户去。
    """
    ensure_builtin_capabilities(db, tenant_id)
    db.commit()


@router.get("/tenants/current", response_model=TenantRead, responses=_ERRORS)
def get_current_tenant(
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    tenant = get_tenant(db, principal.tenant_id)
    if tenant is None:
        raise AppError(ErrorCode.NOT_FOUND, "租户不存在", status_code=404)
    return tenant


@router.get("/memberships", response_model=Page[MembershipRead])
def list_memberships(
    limit: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    offset: int = Query(0, ge=0),
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    total = count_rows(db, Membership)
    items = db.scalars(
        select(Membership).order_by(Membership.created_at, Membership.id).limit(limit).offset(offset)
    ).all()
    return Page[MembershipRead](items=as_read(MembershipRead, items), total=total, limit=limit, offset=offset)


@router.post(
    "/memberships",
    response_model=MembershipRead,
    status_code=status.HTTP_201_CREATED,
    responses=_ERRORS,
)
def add_membership(
    payload: MembershipCreate,
    principal: Principal = Depends(require_permission(WRITE_MEMBERS)),
    db: Session = Depends(get_db),
):
    membership = create_membership(
        db,
        subject=payload.subject,
        role=payload.role,
        max_sensitivity=payload.max_sensitivity,
    )
    AuditService(db).record(
        action="membership.create",
        actor=principal_actor(principal),
        resource=f"membership:{payload.subject}",
        decision="allow",
        reason=f"加入租户，角色 {payload.role}",
        detail={"role": payload.role, "max_sensitivity": membership.max_sensitivity},
    )
    db.commit()
    db.refresh(membership)
    return membership


@router.patch("/memberships/{membership_id}", response_model=MembershipRead, responses=_ERRORS)
def update_membership(
    membership_id: str,
    payload: MembershipUpdate,
    principal: Principal = Depends(require_permission(WRITE_MEMBERS)),
    db: Session = Depends(get_db),
):
    membership = get_or_404(db, Membership, membership_id, "Membership")
    previous = membership.role
    if previous == "admin" and payload.role != "admin":
        # 降级前先确认：这是不是最后一个 admin 成员。
        _ensure_not_last_admin(db, membership, principal=principal, action="membership.update")
    membership.role = payload.role
    if payload.max_sensitivity is not None:
        # 可读级别上限（V0.5）。与角色放在同一条更新里：
        # 「把一个人降成只看 L2」通常是一次动作，拆两次容易漏。
        membership.max_sensitivity = payload.max_sensitivity
    AuditService(db).record(
        action="membership.update",
        actor=principal_actor(principal),
        resource=f"membership:{membership.subject}",
        decision="allow",
        reason=f"角色 {previous} → {payload.role}",
        detail={"from": previous, "to": payload.role, "max_sensitivity": membership.max_sensitivity},
    )
    db.commit()
    db.refresh(membership)
    return membership


@router.delete(
    "/memberships/{membership_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=_ERRORS,
)
def remove_membership(
    membership_id: str,
    principal: Principal = Depends(require_permission(WRITE_MEMBERS)),
    db: Session = Depends(get_db),
):
    membership = get_or_404(db, Membership, membership_id, "Membership")
    subject = membership.subject
    # 删之前先确认：这是不是最后一个 admin 成员。
    _ensure_not_last_admin(db, membership, principal=principal, action="membership.delete")
    db.delete(membership)
    AuditService(db).record(
        action="membership.delete",
        actor=principal_actor(principal),
        resource=f"membership:{subject}",
        decision="allow",
        reason="移出租户",
    )
    db.commit()

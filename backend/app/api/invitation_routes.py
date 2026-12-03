"""成员邀请接口。

邀请令牌是**一次性**的：创建响应里返回明文，之后只存摘要。
接受时 subject 取自认证主体，不接受请求体自带身份（见 services/invitations.py）。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_principal, principal_actor, require_permission
from app.core.security import WRITE_MEMBERS, Principal
from app.schemas.dto import ErrorEnvelope
from app.schemas.invitation_dto import (
    InvitationAccept,
    InvitationAcceptResult,
    InvitationCreate,
    InvitationCreated,
    InvitationRead,
)
from app.services import invitations
from app.services.audit import AuditService

_ERRORS = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    404: {"model": ErrorEnvelope, "description": "邀请不存在"},
    422: {"model": ErrorEnvelope, "description": "参数非法 / 已接受 / 已过期"},
}

router = APIRouter(prefix="/api/v1", tags=["invitations"], dependencies=[Depends(get_principal)])


def _read(row) -> InvitationRead:
    return InvitationRead(
        id=row.id,
        email=row.email,
        provider=row.provider,
        role=row.role,
        invited_by=row.invited_by,
        expires_at=row.expires_at,
        accepted_at=row.accepted_at,
        created_at=row.created_at,
        status=invitations.invitation_status(row),
    )


@router.post(
    "/memberships/invitations",
    response_model=InvitationCreated,
    status_code=status.HTTP_201_CREATED,
    responses=_ERRORS,
)
def create_invitation(
    payload: InvitationCreate,
    principal: Principal = Depends(require_permission(WRITE_MEMBERS)),
    db: Session = Depends(get_db),
):
    row, token = invitations.create_invitation(
        db,
        email=payload.email,
        role=payload.role,
        provider=payload.provider,
        ttl_hours=payload.ttl_hours,
        invited_by=principal_actor(principal),
    )
    AuditService(db).record(
        action="membership.invitation.created",
        actor=principal_actor(principal),
        resource=f"invitation:{row.id}",
        decision="allow",
        reason="创建成员邀请",
        # 审计里不记令牌，也不记完整邮箱（只记域名，够定位问题）
        detail={"role": row.role, "provider": row.provider,
                "email_domain": row.email.split("@")[-1]},
    )
    db.commit()
    return InvitationCreated(**_read(row).model_dump(), token=token)


@router.get(
    "/memberships/invitations",
    response_model=list[InvitationRead],
    responses=_ERRORS,
)
def list_invitations(
    _principal: Principal = Depends(require_permission(WRITE_MEMBERS)),
    db: Session = Depends(get_db),
):
    return [_read(row) for row in invitations.list_invitations(db)]


@router.delete(
    "/memberships/invitations/{invitation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=_ERRORS,
)
def revoke_invitation(
    invitation_id: str,
    principal: Principal = Depends(require_permission(WRITE_MEMBERS)),
    db: Session = Depends(get_db),
):
    invitations.revoke_invitation(db, invitation_id)
    AuditService(db).record(
        action="membership.invitation.revoked",
        actor=principal_actor(principal),
        resource=f"invitation:{invitation_id}",
        decision="allow",
        reason="撤销成员邀请",
    )
    db.commit()
    return None


@router.post(
    "/auth/invitations/accept",
    response_model=InvitationAcceptResult,
    responses=_ERRORS,
)
def accept_invitation(
    payload: InvitationAccept,
    principal: Principal = Depends(get_principal),
    db: Session = Depends(get_db),
):
    """接受邀请。需要登录身份（OIDC / 密码），API Key 不接受。"""
    membership, row = invitations.accept_invitation(
        db, token=payload.token, principal=principal,
    )
    AuditService(db).record(
        action="membership.invitation.accepted",
        actor=principal_actor(principal),
        resource=f"invitation:{row.id}",
        decision="allow",
        reason="接受成员邀请",
        detail={"role": membership.role, "subject": membership.subject},
    )
    db.commit()
    return InvitationAcceptResult(
        membership_id=membership.id,
        tenant_id=membership.tenant_id,
        subject=membership.subject,
        role=membership.role,
    )

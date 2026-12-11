"""成员邀请接口。

四个端点，三个要登录态、一个不要：

- `POST /api/v1/invitations`：建邀请（`write:members`）。响应里**一次性**返回令牌明文。
- `GET /api/v1/invitations`：列本租户的邀请（`read`）。**不回传令牌**。
- `POST /api/v1/invitations/{id}/revoke`：撤销邀请（`write:members`）。
- `POST /api/v1/invitations/accept`：接受邀请。**唯一不需要登录态的端点**——
  它靠一次性令牌自证身份（这正是邀请存在的意义：管理员事先不知道对方的 sub，
  对方也不必先有账号）。

敏感操作**先审计后执行**，失败也留痕（见 services/identity/membership_invitations.py）。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.api.contracts import ResponsesSpec
from app.api.deps import principal_actor, require_permission
from app.api.helpers import count_rows
from app.core.errors import AppError
from app.core.security import READ, WRITE_MEMBERS, Principal
from app.db.session import get_db
from app.models.entities import MembershipInvitation
from app.schemas.dto import ErrorEnvelope, Page
from app.schemas.invitation_dto import (
    InvitationAccept,
    InvitationAcceptResult,
    InvitationCreate,
    InvitationCreated,
    InvitationRead,
)
from app.services.audit.service import AuditService
from app.services.identity.membership_invitations import (
    ACTION_INVITE,
    ACTION_INVITE_REVOKE,
    accept_invitation,
    create_invitation,
    invitation_status,
    list_invitations,
    revoke_invitation,
)

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200

_ERRORS: ResponsesSpec = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    404: {"model": ErrorEnvelope, "description": "邀请不存在"},
    409: {"model": ErrorEnvelope, "description": "冲突（已接受 / 已是成员 / 无法认领身份）"},
    422: {"model": ErrorEnvelope, "description": "参数非法 / 邀请已过期"},
}

# 注意：这个 router **没有**挂 router 级鉴权依赖——`/invitations/accept` 必须是
# 公开端点。其余三个端点各自挂 `require_permission(...)`。
router = APIRouter(prefix="/api/v1", tags=["invitations"])


def _read(row: MembershipInvitation) -> InvitationRead:
    return InvitationRead(
        id=row.id,
        email=row.email,
        provider=row.provider,
        role=row.role,
        invited_by=row.invited_by,
        expires_at=row.expires_at,
        accepted_at=row.accepted_at,
        created_at=row.created_at,
        status=invitation_status(row),
    )


def _email_domain(email: str) -> str:
    """审计里只记邮箱域名，不记完整邮箱。"""
    value = (email or "").strip()
    return value.split("@")[-1] if "@" in value else ""


@router.post(
    "/invitations",
    response_model=InvitationCreated,
    status_code=status.HTTP_201_CREATED,
    responses=_ERRORS,
)
def create_member_invitation(
    payload: InvitationCreate,
    principal: Principal = Depends(require_permission(WRITE_MEMBERS)),
    db: Session = Depends(get_db),
):
    """建邀请。

    响应里的 `token` 是**唯一**一次能拿到明文令牌的机会——请自行转给被邀人
    （本批不做邮件发送，仓库没有邮件基建）。
    """
    # 先审计后执行：意图先落库，后面真失败了也有痕迹。
    AuditService(db).record(
        action=ACTION_INVITE,
        actor=principal_actor(principal),
        resource="invitation:new",
        decision="allow",
        reason="创建成员邀请",
        # 审计里不记令牌，也不记完整邮箱（只记域名，够定位问题）
        detail={
            "role": payload.role,
            "provider": payload.provider,
            "email_domain": _email_domain(payload.email),
        },
    )
    db.commit()

    try:
        row, token = create_invitation(
            db,
            email=payload.email,
            role=payload.role,
            provider=payload.provider,
            expires_in_hours=payload.expires_in_hours,
            invited_by=principal_actor(principal),
        )
    except AppError as exc:
        AuditService(db).record(
            action=ACTION_INVITE,
            actor=principal_actor(principal),
            resource="invitation:new",
            decision="deny",
            reason=exc.message,
            detail={
                "role": payload.role,
                "provider": payload.provider,
                "email_domain": _email_domain(payload.email),
            },
        )
        db.commit()
        raise

    db.commit()
    db.refresh(row)
    return InvitationCreated(**_read(row).model_dump(), token=token)


@router.get("/invitations", response_model=Page[InvitationRead], responses=_ERRORS)
def list_member_invitations(
    limit: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    offset: int = Query(0, ge=0),
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """列本租户的邀请。**列表永远不回传令牌**——明文只在创建响应里出现过。"""
    total = count_rows(db, MembershipInvitation)
    items = list_invitations(db, limit=limit, offset=offset)
    return Page[InvitationRead](items=[_read(row) for row in items], total=total, limit=limit, offset=offset)


@router.post(
    "/invitations/{invitation_id}/revoke",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=_ERRORS,
)
def revoke_member_invitation(
    invitation_id: str,
    principal: Principal = Depends(require_permission(WRITE_MEMBERS)),
    db: Session = Depends(get_db),
):
    """撤销邀请：删掉这一行，之后拿令牌接受会得到 404。"""
    AuditService(db).record(
        action=ACTION_INVITE_REVOKE,
        actor=principal_actor(principal),
        resource=f"invitation:{invitation_id}",
        decision="allow",
        reason="撤销成员邀请",
    )
    db.commit()

    revoke_invitation(db, invitation_id)
    db.commit()
    return None


@router.post("/invitations/accept", response_model=InvitationAcceptResult, responses=_ERRORS)
def accept_member_invitation(
    payload: InvitationAccept,
    db: Session = Depends(get_db),
):
    """接受邀请——**唯一不需要登录态的端点**，靠一次性令牌自证身份。

    租户由邀请本身决定（请求里没有租户参数），身份按邮箱认领平台已知的账号。
    """
    membership, _row = accept_invitation(db, token=payload.token)
    return InvitationAcceptResult(
        membership_id=membership.id,
        tenant_id=membership.tenant_id,
        subject=membership.subject,
        role=membership.role,
    )

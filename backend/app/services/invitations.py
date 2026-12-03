"""成员邀请：先发一次性令牌，接受时再绑定身份。

为什么需要：`POST /memberships` 要求管理员**事先知道对方的 IdP subject**
（如 `oidc:github|12345`），但对方还没登录过，管理员根本不知道那个 sub。
邀请把这一步变成「先发令牌，接受时再绑定」。

三条硬约束：

1. **只存令牌摘要**（SHA-256）。明文只在创建响应里出现一次。
2. **一次性 + 过期**：接受后写 `accepted_at`；过期后不可用。撤销即删除。
3. **接受者只能绑定自己的身份**：subject 取自认证主体（OIDC 的
   `oidc:<sub>` / 密码账号的 `local:<subject>`），不接受请求体里自带 subject——
   否则拿到令牌的人可以冒充任意身份。
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import UTC, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.core.security import ROLES, Principal
from app.models.entities import Membership, MembershipInvitation, now_utc

TOKEN_PREFIX = "inv_"
DEFAULT_TTL_HOURS = 7 * 24
MAX_TTL_HOURS = 30 * 24


def _aware(value):
    """SQLite 读回来的是 naive datetime（存的是 UTC），比较前补时区。"""
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _status(row: MembershipInvitation) -> str:
    if row.accepted_at is not None:
        return "accepted"
    if row.expires_at is not None and _aware(row.expires_at) <= now_utc():
        return "expired"
    return "pending"


def create_invitation(
    db: Session,
    *,
    email: str,
    role: str,
    provider: str = "oidc",
    ttl_hours: int = DEFAULT_TTL_HOURS,
    invited_by: str | None = None,
) -> tuple[MembershipInvitation, str]:
    email = (email or "").strip()
    if "@" not in email:
        raise AppError(ErrorCode.VALIDATION_ERROR, "邀请需要一个有效的邮箱", status_code=422)
    if role not in ROLES:
        raise AppError(ErrorCode.VALIDATION_ERROR, f"未知角色：{role}", status_code=422)
    provider = (provider or "oidc").strip().lower()
    if provider not in {"oidc", "local", "ldap"}:
        raise AppError(ErrorCode.VALIDATION_ERROR, f"未知身份来源：{provider}", status_code=422)
    hours = max(1, min(int(ttl_hours or DEFAULT_TTL_HOURS), MAX_TTL_HOURS))

    raw = TOKEN_PREFIX + secrets.token_urlsafe(32)
    row = MembershipInvitation(
        token_hash=hash_token(raw),
        email=email,
        provider=provider,
        role=role,
        invited_by=invited_by,
        expires_at=now_utc() + timedelta(hours=hours),
    )
    db.add(row)
    db.flush()
    return row, raw


def list_invitations(db: Session) -> list[MembershipInvitation]:
    return list(
        db.scalars(
            select(MembershipInvitation).order_by(
                MembershipInvitation.created_at.desc(), MembershipInvitation.id
            )
        ).all()
    )


def get_invitation(db: Session, invitation_id: str) -> MembershipInvitation:
    row = db.get(MembershipInvitation, invitation_id)
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND, "邀请不存在", status_code=404)
    return row


def revoke_invitation(db: Session, invitation_id: str) -> None:
    db.delete(get_invitation(db, invitation_id))
    db.flush()


def accept_invitation(db: Session, *, token: str, principal: Principal) -> tuple[Membership, MembershipInvitation]:
    """接受邀请：把当前认证主体绑成租户成员。

    - 只接受**人**的身份（OIDC / 密码），API Key 是凭据不是人；
    - 令牌在**当前租户**内查找：邀请属于某个租户，跨租户接受应该走目标租户入口；
    - 幂等：已经是成员时只把邀请标记为已接受，不改已有角色（避免借邀请提权）。
    """
    if principal.auth_method not in {"oidc", "password"}:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "请用登录身份（OIDC / 账号密码）接受邀请，API Key 不接受邀请",
            status_code=422,
        )
    cleaned = (token or "").strip()
    if not cleaned:
        raise AppError(ErrorCode.VALIDATION_ERROR, "邀请令牌不能为空", status_code=422)

    row = db.scalar(
        select(MembershipInvitation).where(
            MembershipInvitation.token_hash == hash_token(cleaned)
        )
    )
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND, "邀请不存在或已被撤销", status_code=404)
    if row.accepted_at is not None:
        raise AppError(ErrorCode.VALIDATION_ERROR, "邀请已经被接受", status_code=422)
    if _aware(row.expires_at) <= now_utc():
        raise AppError(ErrorCode.VALIDATION_ERROR, "邀请已过期", status_code=422)

    subject = principal.key_id
    membership = db.scalar(
        select(Membership).where(
            Membership.subject == subject, Membership.tenant_id == row.tenant_id
        )
    )
    if membership is None:
        membership = Membership(subject=subject, role=row.role, tenant_id=row.tenant_id)
        db.add(membership)
        db.flush()
    row.accepted_at = now_utc()
    db.flush()
    return membership, row


def invitation_status(row: MembershipInvitation) -> str:
    return _status(row)

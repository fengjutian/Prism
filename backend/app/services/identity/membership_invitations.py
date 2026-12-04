"""成员邀请：管理员不必事先知道对方的 IdP subject 也能把人拉进租户。

`POST /memberships` 要求管理员**事先知道**用户的 IdP subject（如 `oidc:github|12345`），
但对方还没登录过，那个 sub 谁也不知道。邀请把这一步拆成两段：

1. 管理员按**邮箱**发一张一次性邀请（令牌明文只返回一次，库里只存 SHA-256）；
2. 被邀人拿令牌接受邀请，接受时才把「身份」和「租户成员关系」绑上。

三条硬约束：

1. **只存令牌摘要**（SHA-256）——与 `ApiKey.key_hash`、`PasswordSession.token_hash` 一致。
   明文只在创建响应里出现一次，之后任何接口都拿不到。
2. **身份靠「provider + email」认领，不靠请求体**：邀请表里**不存 subject**
   （对方还没登录，sub 未知）。接受时用邮箱去找平台**已经知道的**身份，
   找到的 subject 与登录时的 `Principal.key_id` 字面一致。
3. **跨租户只认发起邀请的那个租户**：接受时不接受任何租户参数，
   租户一律取自邀请行，拿到令牌也进不了别的租户。
"""

from __future__ import annotations

import hashlib
import logging
import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.core.security import ROLES
from app.core.tenancy import current_tenant, reset_tenant, set_tenant
from app.db.tenancy import INCLUDE_ALL_TENANTS
from app.models.entities import Membership, MembershipInvitation, User, now_utc
from app.services.audit.service import AuditService
from app.services.identity.tenants import assert_tenant_active, create_membership
from app.services.identity.users import UserService

logger = logging.getLogger(__name__)

TOKEN_PREFIX = "inv_"
DEFAULT_EXPIRES_IN_HOURS = 72
MAX_EXPIRES_IN_HOURS = 24 * 30
# 接受时用哪条路径拿身份。oidc = IdP 登录；local = 用户名密码；ldap = 目录绑定。
INVITATION_PROVIDERS = ("oidc", "local", "ldap")

STATUS_PENDING = "pending"
STATUS_ACCEPTED = "accepted"
STATUS_EXPIRED = "expired"

# 审计动作名（对外契约，见 docs/features/governance/membership-invitations.md）
ACTION_INVITE = "membership.invite"
ACTION_INVITE_ACCEPT = "membership.invite_accept"
ACTION_INVITE_REVOKE = "membership.invite_revoke"


# ---------------------------------------------------------------------------
# 令牌
# ---------------------------------------------------------------------------


def hash_token(raw: str) -> str:
    """邀请令牌只存 SHA-256 摘要。"""
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def generate_token() -> str:
    return TOKEN_PREFIX + secrets.token_urlsafe(32)


def _aware(value: datetime | None) -> datetime | None:
    """SQLite 读回来的是 naive datetime（存的是 UTC），比较前补时区。"""
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


# ---------------------------------------------------------------------------
# 状态
# ---------------------------------------------------------------------------


def is_expired(row: MembershipInvitation, *, now: datetime | None = None) -> bool:
    expires_at = _aware(row.expires_at)
    if expires_at is None:
        return False
    return expires_at <= (now or now_utc())


def invitation_status(row: MembershipInvitation) -> str:
    """pending / accepted / expired。撤销的邀请已被删除，没有第四种状态。"""
    if row.accepted_at is not None:
        return STATUS_ACCEPTED
    if is_expired(row):
        return STATUS_EXPIRED
    return STATUS_PENDING


# ---------------------------------------------------------------------------
# 创建 / 查询 / 撤销
# ---------------------------------------------------------------------------


def create_invitation(
    db: Session,
    *,
    email: str,
    role: str = "viewer",
    provider: str = "oidc",
    expires_in_hours: int = DEFAULT_EXPIRES_IN_HOURS,
    invited_by: str | None = None,
) -> tuple[MembershipInvitation, str]:
    """建一张邀请，返回 (行, 令牌明文)。

    明文**只在这里返回一次**：调用方负责把它交给管理员，之后库里只有摘要。
    """
    email = (email or "").strip()
    if "@" not in email or len(email) > 320:
        raise AppError(ErrorCode.VALIDATION_ERROR, "邀请需要一个有效的邮箱", status_code=422)
    if role not in ROLES:
        raise AppError(ErrorCode.VALIDATION_ERROR, f"未知角色 {role}", status_code=422)
    provider = (provider or "oidc").strip().lower()
    if provider not in INVITATION_PROVIDERS:
        raise AppError(ErrorCode.VALIDATION_ERROR, f"未知身份来源 {provider}", status_code=422)
    hours = max(1, min(int(expires_in_hours or DEFAULT_EXPIRES_IN_HOURS), MAX_EXPIRES_IN_HOURS))

    raw = generate_token()
    row = MembershipInvitation(
        token_hash=hash_token(raw),
        email=email,
        provider=provider,
        role=role,
        invited_by=invited_by,
        expires_at=now_utc() + timedelta(hours=hours),
        tenant_id=current_tenant(),
    )
    db.add(row)
    db.flush()
    return row, raw


def list_invitations(db: Session, *, limit: int | None = None, offset: int = 0) -> list[MembershipInvitation]:
    """列本租户的邀请。**不带令牌**：明文只在创建响应里出现过。"""
    statement = select(MembershipInvitation).order_by(
        MembershipInvitation.created_at.desc(), MembershipInvitation.id
    )
    if limit is not None:
        statement = statement.limit(limit).offset(offset)
    return list(db.scalars(statement).all())


def get_invitation(db: Session, invitation_id: str) -> MembershipInvitation:
    """取本租户的邀请。跨租户访问会被 ORM 的租户过滤挡成 404。"""
    row = db.get(MembershipInvitation, invitation_id)
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND, "邀请不存在", status_code=404)
    return row


def revoke_invitation(db: Session, invitation_id: str) -> MembershipInvitation:
    """撤销邀请。

    撤销 = 删行：表里没有 `revoked_at` 列（实体是既有资产，不在本批的改动范围里），
    而留着一条「已撤销但还能被找到」的行更容易被误当成有效邀请。
    撤销动作本身由审计留痕。
    """
    row = get_invitation(db, invitation_id)
    db.delete(row)
    db.flush()
    return row


def find_by_token(db: Session, token: str) -> MembershipInvitation | None:
    """按令牌找邀请。

    **跨租户读**：接受邀请的请求还没有登录态，租户未知，而令牌本身就是要加入的
    那个租户的唯一凭据——所以这里必须显式绕过租户过滤（令牌对得上就行，
    对不上就是不存在）。之后的写入一律落回邀请自己的租户。
    """
    cleaned = (token or "").strip()
    if not cleaned:
        return None
    return db.scalar(
        select(MembershipInvitation)
        .where(MembershipInvitation.token_hash == hash_token(cleaned))
        .execution_options(**{INCLUDE_ALL_TENANTS: True})
    )


# ---------------------------------------------------------------------------
# 接受：身份绑定
# ---------------------------------------------------------------------------


def find_identity(db: Session, invitation: MembershipInvitation) -> tuple[str, str] | None:
    """按邮箱找平台**已经知道的**身份，返回 (subject, display_name)。

    邀请表里**没有 subject**——对方还没登录，`sub` 未知。这里只用平台已知的身份认领：

    1. 先在邀请所属的租户里按邮箱找人（那个人在这个租户的档案）；
    2. 再跨租户按邮箱找——身份是**全局**的：同一个 IdP 账号在多个租户里是同一个人，
       他的 subject（`oidc:<sub>`）在任何租户都该是同一个字符串。

    找不到就返回 None（调用方明确报错）：宁可让对方先登录一次，也不猜一个 subject——
    猜出来的 subject 与登录时的 `Principal.key_id` 对不上，成员关系就永远不会生效
    （这是这套机制最容易踩的坑）。
    """
    email = (invitation.email or "").strip()
    if not email:
        return None

    # 1. 本租户优先
    local = db.scalar(
        select(User).where(
            func.lower(User.email) == email.lower(),
            User.tenant_id == invitation.tenant_id,
        )
    )
    if local is not None:
        return local.subject, local.display_name

    # 2. 跨租户找同一个身份（显式绕过租户过滤：身份是全局的）
    elsewhere = db.scalars(
        select(User)
        .where(func.lower(User.email) == email.lower())
        .order_by(User.tenant_id == invitation.tenant_id, User.created_at, User.id)
        .limit(1)
        .execution_options(**{INCLUDE_ALL_TENANTS: True})
    ).first()
    if elsewhere is not None:
        return elsewhere.subject, elsewhere.display_name
    return None


def _auth_source_of(subject: str) -> str:
    """从 subject 推出身份来源（`oidc:<sub>` → oidc）。"""
    prefix = subject.split(":", 1)[0] if ":" in subject else ""
    return prefix if prefix in {"oidc", "local", "ldap"} else "local"


def _audit_denied(db: Session, *, resource: str, reason: str, detail: dict) -> None:
    """失败的接受也要留痕：记一条 deny 审计。

    审计行不挂业务外键、也不随业务数据删除，所以它能独立于被回滚的业务事务留下来。
    """
    AuditService(db).record(
        action=ACTION_INVITE_ACCEPT,
        actor="invitation:anonymous",
        resource=resource,
        decision="deny",
        reason=reason,
        detail=detail,
    )
    db.commit()


def accept_invitation(db: Session, *, token: str) -> tuple[Membership, MembershipInvitation]:
    """接受邀请：把被邀人绑成邀请所属租户的成员。

    - 租户**只取自邀请行**：请求里没有任何租户参数，拿到令牌也进不了别的租户；
    - 身份**只从平台已知的人档案里认领**，不接受请求体自带 subject
      （否则拿到令牌的人可以冒充任意身份）；
    - 一次性：接受后写 `accepted_at`，同一个令牌不能接受第二次。
    """
    row = find_by_token(db, token)
    if row is None:
        _audit_denied(
            db,
            resource="invitation:unknown",
            reason="邀请不存在或已被撤销",
            detail={"token_hint": token[:8]},
        )
        raise AppError(ErrorCode.NOT_FOUND, "邀请不存在或已被撤销", status_code=404)
    if row.accepted_at is not None:
        _audit_denied(
            db,
            resource=f"invitation:{row.id}",
            reason="邀请已被接受，不能重复使用",
            detail={"invitation_id": row.id, "tenant_id": row.tenant_id},
        )
        raise AppError(ErrorCode.CONFLICT, "邀请已经被接受，不能重复使用", status_code=409)
    if is_expired(row):
        _audit_denied(
            db,
            resource=f"invitation:{row.id}",
            reason="邀请已过期",
            detail={"invitation_id": row.id, "tenant_id": row.tenant_id},
        )
        raise AppError(ErrorCode.VALIDATION_ERROR, "邀请已过期", status_code=422)

    # 之后的写入一律落在邀请自己的租户里（审计也不例外）。
    tenant_token = set_tenant(row.tenant_id)
    try:
        assert_tenant_active(db, row.tenant_id)

        identity = find_identity(db, row)
        if identity is None:
            raise AppError(
                ErrorCode.CONFLICT,
                "这个邮箱还没有在平台建立过身份，认领不了："
                "请让对方先登录一次，或由管理员先建一个带该邮箱的账号，再接受邀请",
                status_code=409,
            )
        subject, display_name = identity

        # 先审计后执行：审计先落库，再动数据——这样即使后面失败，留痕也已经在了。
        AuditService(db).record(
            action=ACTION_INVITE_ACCEPT,
            actor=f"invitation:{row.id}",
            resource=f"membership:{subject}",
            decision="allow",
            reason="接受成员邀请",
            detail={
                "invitation_id": row.id,
                "subject": subject,
                "role": row.role,
                "email_domain": _email_domain(row.email),
            },
        )
        db.commit()

        # 先建人再建成员关系（见 docs/features/planning/gap-closing-plan.md §4.2）。
        def _ensure_user():
            return UserService(db).get_or_create(
                subject=subject,
                display_name=display_name or subject,
                auth_source=_auth_source_of(subject),
                tenant_id=row.tenant_id,
                email=row.email,
            )

        _ensure_user()
        db.flush()

        try:
            membership = create_membership(db, subject=subject, role=row.role)
            db.flush()
        except IntegrityError:
            # 并发接受同一个邀请：唯一约束挡住了一个，回读已存在的那条，
            # 不让并发把请求打成 500（照 services/identity/users.py 的写法）。
            db.rollback()
            _ensure_user()
            existing = db.scalar(
                select(Membership).where(
                    Membership.subject == subject,
                    Membership.tenant_id == row.tenant_id,
                )
            )
            if existing is None:
                raise
            membership = existing

        row.accepted_at = now_utc()
        db.commit()
        db.refresh(membership)
        return membership, row
    except AppError:
        # 失败留痕：这次接受记成拒绝（allow 的审计已经先落库，不会被回滚带走）。
        AuditService(db).record(
            action=ACTION_INVITE_ACCEPT,
            actor=f"invitation:{row.id}",
            resource=f"invitation:{row.id}",
            decision="deny",
            reason="接受邀请失败",
            detail={
                "invitation_id": row.id,
                "tenant_id": row.tenant_id,
                "email_domain": _email_domain(row.email),
            },
        )
        db.commit()
        raise
    finally:
        reset_tenant(tenant_token)


def _email_domain(email: str) -> str:
    """审计里只记邮箱域名，不记完整邮箱（够定位问题，又不把邀请对象摊在审计里）。"""
    value = (email or "").strip()
    return value.split("@")[-1] if "@" in value else ""

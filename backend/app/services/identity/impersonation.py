"""跨租户 impersonation：受控、限时、全审计的代操作。

它不是「静默切租户」：

- 必须由**平台超管**发起，必须填原因；
- 有模式（read_only / read_write）与硬过期（默认 30 分钟，最长 8 小时）；
- 令牌只存 SHA-256，明文只在创建响应出现一次；
- 写操作额外留 `impersonation.write` 审计，read_only 下直接 403。
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.core.tenancy import reset_tenant, set_tenant
from app.db.tenancy import INCLUDE_ALL_TENANTS
from app.models.entities import (
    ImpersonationGrant,
    ImpersonationSession,
    Tenant,
    now_utc,
)
from app.services.audit.service import AuditService
from app.services.identity.tenants import STATUS_ACTIVE

TOKEN_PREFIX = "imp_"
MODE_READ_ONLY = "read_only"
MODE_READ_WRITE = "read_write"
MODES = (MODE_READ_ONLY, MODE_READ_WRITE)
DEFAULT_TTL_MINUTES = 30
MAX_TTL_MINUTES = 8 * 60
MIN_REASON_CHARS = 5


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def generate_token() -> str:
    return TOKEN_PREFIX + secrets.token_urlsafe(32)


def _audit(
    db: Session,
    *,
    action: str,
    actor: str,
    tenant_id: str,
    reason: str,
    detail: dict | None = None,
    decision: str = "allow",
) -> None:
    """审计行必须落在**目标租户**里：调用方需要已经切好租户上下文。"""
    AuditService(db).record(
        action=action,
        actor=actor,
        resource=f"tenant:{tenant_id}",
        decision=decision,
        reason=reason,
        detail=detail or {},
    )


def create_grant(
    db: Session,
    *,
    tenant_id: str,
    grantor: str,
    target_user: str | None = None,
    reason: str,
    mode: str = MODE_READ_ONLY,
    ttl_minutes: int = DEFAULT_TTL_MINUTES,
    ip: str | None = None,
    user_agent: str | None = None,
) -> tuple[ImpersonationGrant, ImpersonationSession, str]:
    reason = (reason or "").strip()
    if len(reason) < MIN_REASON_CHARS:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"代操作必须填写原因（至少 {MIN_REASON_CHARS} 个字符）",
            status_code=422,
        )
    if mode not in MODES:
        raise AppError(ErrorCode.VALIDATION_ERROR, f"未知模式：{mode}", status_code=422)
    ttl = max(1, min(int(ttl_minutes or DEFAULT_TTL_MINUTES), MAX_TTL_MINUTES))

    token = set_tenant(tenant_id)
    try:
        tenant = db.get(Tenant, tenant_id)
        if tenant is None or tenant.status != STATUS_ACTIVE:
            raise AppError(ErrorCode.NOT_FOUND, "目标租户不存在或已停用", status_code=404)
        grant = ImpersonationGrant(
            tenant_id=tenant_id,
            grantor=grantor,
            target_user=(target_user or None),
            reason=reason,
            mode=mode,
            expires_at=now_utc() + timedelta(minutes=ttl),
        )
        db.add(grant)
        db.flush()
        raw = generate_token()
        session = ImpersonationSession(
            tenant_id=tenant_id,
            grant_id=grant.id,
            token_hash=hash_token(raw),
            ip=(ip or None),
            user_agent=(user_agent or "")[:300] or None,
        )
        db.add(session)
        db.flush()
        _audit(
            db,
            action="impersonation.grant.created",
            actor=grantor,
            tenant_id=tenant_id,
            reason="创建代操作授权",
            detail={"grant_id": grant.id, "mode": mode, "ttl_minutes": ttl, "target_user": target_user},
        )
        return grant, session, raw
    finally:
        reset_tenant(token)


def list_grants(db: Session, *, tenant_id: str | None = None) -> list[ImpersonationGrant]:
    statement = select(ImpersonationGrant).order_by(ImpersonationGrant.created_at.desc())
    if tenant_id:
        statement = statement.where(ImpersonationGrant.tenant_id == tenant_id)
    statement = statement.execution_options(**{INCLUDE_ALL_TENANTS: True})
    return list(db.scalars(statement).all())


def get_grant(db: Session, grant_id: str) -> ImpersonationGrant:
    row = db.scalar(
        select(ImpersonationGrant)
        .where(ImpersonationGrant.id == grant_id)
        .execution_options(**{INCLUDE_ALL_TENANTS: True})
    )
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND, "代操作授权不存在", status_code=404)
    return row


def revoke_grant(db: Session, grant_id: str, *, actor: str) -> ImpersonationGrant:
    grant = get_grant(db, grant_id)
    token = set_tenant(grant.tenant_id)
    try:
        grant.revoked_at = now_utc()
        db.execute(
            update(ImpersonationSession)
            .where(
                ImpersonationSession.grant_id == grant.id,
                ImpersonationSession.ended_at.is_(None),
            )
            .values(ended_at=now_utc())
        )
        _audit(
            db,
            action="impersonation.grant.revoked",
            actor=actor,
            tenant_id=grant.tenant_id,
            reason="撤销代操作授权",
            detail={"grant_id": grant.id},
        )
        db.flush()
        return grant
    finally:
        reset_tenant(token)


def _active_session(db: Session, token_hash: str) -> tuple[ImpersonationSession, ImpersonationGrant]:
    session = db.scalar(
        select(ImpersonationSession)
        .where(ImpersonationSession.token_hash == token_hash)
        .execution_options(**{INCLUDE_ALL_TENANTS: True})
    )
    if session is None or session.ended_at is not None:
        raise AppError(ErrorCode.UNAUTHORIZED, "代操作会话无效或已结束", status_code=401)
    grant = db.scalar(
        select(ImpersonationGrant)
        .where(ImpersonationGrant.id == session.grant_id)
        .execution_options(**{INCLUDE_ALL_TENANTS: True})
    )
    if grant is None or grant.revoked_at is not None:
        raise AppError(ErrorCode.UNAUTHORIZED, "代操作授权已被撤销", status_code=401)
    if _aware(grant.expires_at) <= now_utc():
        raise AppError(ErrorCode.UNAUTHORIZED, "代操作授权已过期", status_code=401)
    return session, grant


def resolve_token(db: Session, raw: str) -> tuple[ImpersonationSession, ImpersonationGrant]:
    """认证层用：解析 `imp_` 令牌，返回会话与授权。"""
    if not raw.startswith(TOKEN_PREFIX):
        raise AppError(ErrorCode.UNAUTHORIZED, "代操作令牌格式非法", status_code=401)
    return _active_session(db, hash_token(raw))


def end_session(db: Session, raw: str, *, actor: str) -> ImpersonationSession:
    session, grant = _active_session(db, hash_token(raw))
    token = set_tenant(session.tenant_id)
    try:
        session.ended_at = now_utc()
        _audit(
            db,
            action="impersonation.session.ended",
            actor=actor,
            tenant_id=session.tenant_id,
            reason="结束代操作会话",
            detail={"grant_id": grant.id, "session_id": session.id},
        )
        db.flush()
        return session
    finally:
        reset_tenant(token)


def log_request(
    db: Session,
    *,
    grant: ImpersonationGrant,
    actor: str,
    session_id: str,
    effective_principal: str,
    path: str,
    method: str,
    write: bool,
    allowed: bool,
) -> None:
    token = set_tenant(grant.tenant_id)
    try:
        _audit(
            db,
            action="impersonation.write" if write else "impersonation.read",
            actor=actor,
            tenant_id=grant.tenant_id,
            reason="代操作请求" if allowed else "只读模式拒绝了写请求",
            decision="allow" if allowed else "deny",
            detail={
                "grant_id": grant.id,
                "session_id": session_id,
                "effective_principal": effective_principal,
                "path": path,
                "method": method,
                "mode": grant.mode,
            },
        )
        db.commit()
    finally:
        reset_tenant(token)

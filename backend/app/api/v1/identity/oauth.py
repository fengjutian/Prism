"""OAuth 授权码登录 / LDAP 登录。

两者都签发与密码登录相同的 `sess_` 会话令牌：认证层只有一条解析路径，
前端也只需要处理一种「登录成功」的结果。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.orm import Session

from app.api.contracts import ResponsesSpec
from app.api.deps import get_db
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.tenancy import reset_tenant, set_tenant
from app.schemas.auth_ext_dto import (
    AuthMethodsRead,
    LdapLoginRequest,
    OAuthCallbackRequest,
    OAuthLoginResult,
    OAuthStartRead,
)
from app.schemas.dto import ErrorEnvelope, PasswordLoginResult
from app.services.audit.service import AuditService
from app.services.identity import ldap_auth, oauth_login

_ERRORS: ResponsesSpec = {
    401: {"model": ErrorEnvelope, "description": "凭据无效"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    404: {"model": ErrorEnvelope, "description": "功能未启用"},
    422: {"model": ErrorEnvelope, "description": "参数非法 / state 过期"},
    503: {"model": ErrorEnvelope, "description": "未配置或缺少可选依赖"},
}

router = APIRouter(prefix="/api/v1", tags=["auth-ext"])


def _safe_next(value: str | None) -> str:
    """只允许站内相对路径，挡住 `//evil.com` 这类开放重定向。"""
    candidate = (value or "/chat").strip()
    if not candidate.startswith("/") or candidate.startswith("//"):
        return "/chat"
    return candidate[:500]


@router.get("/auth/methods", response_model=AuthMethodsRead)
def auth_methods():
    """登录页据此决定显示哪些入口（公开接口，不泄露任何凭据）。"""
    return AuthMethodsRead(
        password=True,
        oidc=settings.oidc_enabled,
        oauth=oauth_login.enabled(),
        ldap=ldap_auth.enabled(),
    )


@router.get("/auth/oauth/start", response_model=OAuthStartRead, responses=_ERRORS)
def oauth_start(request: Request, next: str | None = Query(default="/chat")):
    oauth_login.require_enabled()
    origin = (request.headers.get("origin") or "").strip()
    if not origin:
        origin = str(request.base_url).rstrip("/")
    redirect_uri = oauth_login.default_redirect_uri(origin)
    return OAuthStartRead(
        authorize_url=oauth_login.build_authorize_url(
            redirect_uri=redirect_uri,
            next_path=_safe_next(next),
        ),
        redirect_uri=redirect_uri,
    )


@router.post(
    "/auth/oauth/callback",
    response_model=OAuthLoginResult,
    responses=_ERRORS,
)
async def oauth_callback(payload: OAuthCallbackRequest, db: Session = Depends(get_db)):
    user, raw, session, next_path = await oauth_login.complete_login(
        db,
        code=payload.code,
        state=payload.state,
    )
    tenant_token = set_tenant(user.tenant_id)
    try:
        AuditService(db).record(
            action="auth.oauth_login",
            actor=f"user:{user.subject}",
            resource="session",
            decision="allow",
            reason="OAuth 授权码登录",
            detail={"session_id": session.id, "user_id": user.id},
        )
        db.commit()
    finally:
        reset_tenant(tenant_token)
    return OAuthLoginResult(
        access_token=raw,
        token_type="bearer",
        expires_at=session.expires_at,
        next=_safe_next(next_path),
    )


@router.post("/auth/ldap/login", response_model=PasswordLoginResult, responses=_ERRORS)
def ldap_login(payload: LdapLoginRequest, db: Session = Depends(get_db)):
    user, raw, session = ldap_auth.login(
        db,
        username=payload.username,
        password=payload.password,
    )
    tenant_token = set_tenant(user.tenant_id)
    try:
        AuditService(db).record(
            action="auth.ldap_login",
            actor=f"user:{user.subject}",
            resource="session",
            decision="allow",
            reason="LDAP 登录",
            detail={"session_id": session.id, "user_id": user.id},
        )
        db.commit()
    finally:
        reset_tenant(tenant_token)
    return PasswordLoginResult(
        access_token=raw,
        token_type="bearer",
        expires_at=session.expires_at,
    )


__all__ = ["router", "status"]


def _unused() -> AppError:  # pragma: no cover
    return AppError(ErrorCode.INTERNAL_ERROR, "unreachable", status_code=500)

"""OAuth 2.0 授权码登录（通用实现）。

不绑定某一家 IdP：三个端点（authorize / token / userinfo）都来自配置，
所以 GitHub、Google、自建 Keycloak 都能接。

三个设计点：

1. **state 是签名的无状态令牌**：`base64(payload).hmac`，payload 里带
   `nonce`、`next`、`ts` 与 PKCE 的 `code_verifier`。服务端不需要 session 表，
   多副本也能校验；过期时间由 `OAUTH_STATE_TTL_SECONDS` 控制。
2. **PKCE（S256）**：即使客户端密钥泄漏，授权码也不能被别的客户端兑换。
3. **身份落库走 `User` + `Membership`**：首次登录自动建人并给默认角色；
   已有成员关系不覆盖——与邀请的「不借登录提权」一致。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Any
from urllib.parse import urlencode

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.security import ROLES
from app.models.entities import Membership, PasswordSession, User
from app.services.identity.password_auth import issue_session
from app.services.identity.users import UserService

# 复用 oidc 的 subject 前缀会让「OIDC 直连」与「OAuth 代理」撞身份；
# 单独一个前缀更诚实，迁移时也容易区分来源。
AUTH_SOURCE_OAUTH = "oauth"


def enabled() -> bool:
    return bool(settings.oauth_login_enabled)


def require_enabled() -> None:
    if not enabled():
        raise AppError(ErrorCode.NOT_FOUND, "OAuth 登录未启用", status_code=404)
    missing = [
        name
        for name, value in (
            ("OAUTH_AUTHORIZE_URL", settings.oauth_authorize_url),
            ("OAUTH_TOKEN_URL", settings.oauth_token_url),
            ("OAUTH_USERINFO_URL", settings.oauth_userinfo_url),
            ("OAUTH_CLIENT_ID", settings.oauth_client_id),
            ("OAUTH_CLIENT_SECRET", settings.oauth_client_secret),
        )
        if not (value or "").strip()
    ]
    if missing:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"OAuth 登录缺少配置：{', '.join(missing)}",
            status_code=503,
        )


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _unb64(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def _sign(payload: bytes) -> str:
    return _b64(hmac.new(settings.oauth_client_secret.encode(), payload, hashlib.sha256).digest())


def make_state(*, next_path: str, code_verifier: str, redirect_uri: str) -> str:
    payload = {
        "next": next_path[:500],
        "redirect_uri": redirect_uri[:1000],
        "verifier": code_verifier,
        "ts": int(time.time()),
        "nonce": secrets.token_urlsafe(12),
    }
    body = _b64(json.dumps(payload, separators=(",", ":")).encode())
    return f"{body}.{_sign(body.encode())}"


def read_state(state: str) -> dict[str, Any]:
    body, _, signature = (state or "").partition(".")
    if not body or not signature:
        raise AppError(ErrorCode.VALIDATION_ERROR, "OAuth state 格式非法", status_code=422)
    expected = _sign(body.encode())
    if not hmac.compare_digest(signature, expected):
        raise AppError(ErrorCode.VALIDATION_ERROR, "OAuth state 签名不匹配", status_code=422)
    try:
        payload = json.loads(_unb64(body))
    except (ValueError, json.JSONDecodeError) as exc:
        raise AppError(ErrorCode.VALIDATION_ERROR, "OAuth state 无法解析", status_code=422) from exc
    ttl = max(60, int(settings.oauth_state_ttl_seconds))
    if int(time.time()) - int(payload.get("ts") or 0) > ttl:
        raise AppError(ErrorCode.VALIDATION_ERROR, "OAuth state 已过期，请重新登录", status_code=422)
    return payload


def pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode()).digest()
    challenge = _b64(digest).rstrip("=")
    return verifier, challenge


def default_redirect_uri(request_base: str) -> str:
    return (settings.oauth_redirect_uri or "").strip() or f"{request_base.rstrip('/')}/auth/oauth/callback"


def build_authorize_url(*, redirect_uri: str, next_path: str = "/chat") -> str:
    require_enabled()
    verifier, challenge = pkce_pair()
    state = make_state(next_path=next_path, code_verifier=verifier, redirect_uri=redirect_uri)
    query = {
        "response_type": "code",
        "client_id": settings.oauth_client_id,
        "redirect_uri": redirect_uri,
        "scope": settings.oauth_scopes,
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    separator = "&" if "?" in settings.oauth_authorize_url else "?"
    return f"{settings.oauth_authorize_url}{separator}{urlencode(query)}"


def _claims_subject(claims: dict[str, Any]) -> tuple[str, str, str]:
    sub = str(claims.get(settings.oauth_subject_field) or "").strip()
    if not sub:
        raise AppError(
            ErrorCode.INTERNAL_ERROR,
            f"OAuth userinfo 缺少 {settings.oauth_subject_field} 字段",
            status_code=502,
        )
    email = str(claims.get(settings.oauth_email_field) or "").strip()
    name = str(claims.get(settings.oauth_name_field) or "").strip() or email or sub
    return sub, email, name


def ensure_membership(db: Session, user: User) -> Membership:
    """首次登录建一条默认角色成员关系；已有角色不覆盖。"""
    membership = db.scalar(
        select(Membership).where(
            Membership.subject == user.subject, Membership.tenant_id == user.tenant_id
        )
    )
    if membership is not None:
        return membership
    role = settings.oauth_default_role if settings.oauth_default_role in ROLES else "viewer"
    membership = Membership(subject=user.subject, role=role, tenant_id=user.tenant_id)
    db.add(membership)
    db.flush()
    return membership


async def complete_login(
    db: Session,
    *,
    code: str,
    state: str,
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[User, str, PasswordSession, str]:
    """兑换授权码、拉 userinfo、落库并签发会话。返回 (user, token, session, next_path)。"""
    require_enabled()
    payload = read_state(state)
    redirect_uri = str(payload.get("redirect_uri") or "")
    code = (code or "").strip()
    if not code:
        raise AppError(ErrorCode.VALIDATION_ERROR, "缺少授权码", status_code=422)

    async with httpx.AsyncClient(timeout=15, transport=transport) as client:
        token_response = await client.post(
            settings.oauth_token_url,
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
                "client_id": settings.oauth_client_id,
                "client_secret": settings.oauth_client_secret,
                "code_verifier": payload.get("verifier") or "",
            },
            headers={"Accept": "application/json"},
        )
        if token_response.status_code >= 400:
            raise AppError(
                ErrorCode.UNAUTHORIZED,
                "OAuth 授权码兑换失败，请重新登录",
                status_code=401,
            )
        try:
            token_payload = token_response.json()
        except ValueError as exc:
            raise AppError(ErrorCode.INTERNAL_ERROR, "OAuth token 响应不是 JSON", status_code=502) from exc
        access_token = str(token_payload.get("access_token") or "")
        if not access_token:
            raise AppError(ErrorCode.INTERNAL_ERROR, "OAuth token 响应缺少 access_token", status_code=502)

        info_response = await client.get(
            settings.oauth_userinfo_url,
            headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
        )
        if info_response.status_code >= 400:
            raise AppError(ErrorCode.UNAUTHORIZED, "OAuth userinfo 拉取失败", status_code=401)
        try:
            claims = info_response.json()
        except ValueError as exc:
            raise AppError(ErrorCode.INTERNAL_ERROR, "OAuth userinfo 不是 JSON", status_code=502) from exc

    sub, email, name = _claims_subject(claims)
    subject = f"{AUTH_SOURCE_OAUTH}:{sub}"
    user = UserService(db).get_or_create(
        subject=subject,
        display_name=name,
        auth_source=AUTH_SOURCE_OAUTH,
    )
    ensure_membership(db, user)
    raw, session = issue_session(db, user)
    db.flush()
    return user, raw, session, str(payload.get("next") or "/chat")


__all__ = [
    "AUTH_SOURCE_OAUTH",
    "build_authorize_url",
    "complete_login",
    "default_redirect_uri",
    "enabled",
    "read_state",
    "require_enabled",
]

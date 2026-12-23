"""鉴权依赖：解析凭据 → 得到 Principal → 校验权限点。"""

from __future__ import annotations

import os
from typing import Annotated

from fastapi import Depends, Header, Request
from sqlalchemy.orm import Session

from app.core import cookie_session
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.i18n import apply_preference_locale
from app.core.oidc import looks_like_jwt, principal_from_token
from app.core.request_context import principal_key_id_var, principal_var
from app.core.security import ANONYMOUS_ADMIN, Principal, looks_like_session_token, principal_for
from app.core.tenancy import set_tenant
from app.db.session import get_db
from app.services.governance.rate_limit import enforce_rate_limit
from app.services.identity import impersonation
from app.services.identity.api_keys import ApiKeyService
from app.services.identity.password_auth import PasswordAuthService
from app.services.identity.tenants import assert_tenant_active, resolve_membership
from app.services.identity.users import resolve_principal_user
from app.services.memory_store import tokens as memory_tokens


def _extract_key(
    authorization: str | None,
    x_api_key: str | None,
    request: Request,
) -> tuple[str | None, bool]:
    """取凭据，返回 (凭据, 是否来自 cookie)。

    **优先级：Authorization 头 > X-API-Key 头 > Cookie**——
    现有客户端（SDK / CLI）走的是头，完全不受 cookie 影响。

    「是否来自 cookie」这个标记很关键：CSRF 校验只对 cookie 认证的写请求生效
    （见 `app/core/cookie_session.py`）。
    """
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip() or None, False
    if x_api_key and x_api_key.strip():
        return x_api_key.strip(), False
    if cookie_session.cookie_enabled():
        cookie_token = request.cookies.get(cookie_session.SESSION_COOKIE_NAME)
        if cookie_token:
            return cookie_token, True
    return None, False


async def authenticate_credentials(raw: str | None, db: Session) -> Principal:
    """凭据 → 身份。

    HTTP 路由（`get_principal`）与 WebSocket 握手（`app/services/identity/ws_auth.py`）
    共用这一份：凭据有三路分流（session token / JWT / API Key），
    写两遍迟早漂移。

    只做「凭据 → 身份」这一件事：限流、租户落地、偏好与成员关系由调用方
    按自己的生命周期安排（HTTP 在依赖里收尾，WS 在握手时收尾）。
    """
    if not settings.auth_enabled:
        # 认证关闭：退化为匿名管理员（仅限本地开发）。
        return ANONYMOUS_ADMIN

    raw = (raw or "").strip()
    if not raw:
        raise AppError(
            ErrorCode.UNAUTHORIZED,
            "缺少凭据：请使用 Authorization: Bearer <API Key 或 JWT> 或 X-API-Key 头",
            status_code=401,
        )

    if looks_like_session_token(raw):
        authenticated = PasswordAuthService(db).authenticate(raw)
        if authenticated is None:
            raise AppError(ErrorCode.UNAUTHORIZED, "登录会话已失效，请重新登录", status_code=401)
        password_user, _session = authenticated
        return principal_for(
            key_id=password_user.subject,
            name=password_user.display_name or password_user.subject,
            role="viewer",
            auth_method="password",
            tenant_id=password_user.tenant_id,
            platform_admin=password_user.is_platform_admin,
            user_id=password_user.id,
        )
    if looks_like_jwt(raw):
        return await principal_from_token(raw)
    api_principal = ApiKeyService(db).authenticate(raw)
    if api_principal is None:
        raise AppError(ErrorCode.UNAUTHORIZED, "API Key 无效或已停用", status_code=401)
    return api_principal


async def get_principal(
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
    x_api_key: Annotated[str | None, Header()] = None,
    db: Session = Depends(get_db),
) -> Principal:
    """解析请求身份，并做每密钥的请求限流。认证关闭时退化为匿名管理员（仅限本地开发）。

    凭据带两个点就按 JWT（OIDC）处理，否则按 API Key 查库：
    我们自己的 API Key 形如 `oak_xxx`，不含点，两者不会混淆。
    """
    raw, from_cookie = _extract_key(authorization, x_api_key, request)
    # CSRF：cookie 认证的写请求必须带 X-CSRF-Token 头。
    # 放在认证之前——没有 CSRF 头的 cookie 写请求根本不该走到「查凭据」那一步。
    cookie_session.enforce_csrf(request, from_cookie=from_cookie)
    grant = None
    impersonation_session = None
    memory_principal = None
    if raw and raw.startswith(memory_tokens.TOKEN_PREFIX):
        # 记忆 MCP 的窄凭据：只代表某个终端，不解析成「人」。
        memory_principal = memory_tokens.principal_for_token(db, raw)
        principal = memory_principal
    elif raw and raw.startswith(impersonation.TOKEN_PREFIX):
        impersonation_session, grant = impersonation.resolve_token(db, raw)
        principal = principal_for(
            key_id=f"imp:{grant.grantor}",
            name=f"{grant.grantor}（代操作）",
            role="admin",
            auth_method="impersonation",
            tenant_id=grant.tenant_id,
            impersonator=grant.grantor,
            impersonation_mode=grant.mode,
        )
    else:
        principal = await authenticate_credentials(raw, db)
    # 认证通过后才限流：拿不到身份的请求没必要占用桶。
    desktop_read = (
        request.method == "GET"
        and (os.getenv("OAOS_DESKTOP_MANAGED") == "1" or os.getenv("OAOS_DESKTOP_CHAT_READS") == "1")
        and getattr(request.scope.get("route"), "path", "")
        in {
            "/api/v1/agents/{agent_id}/conversations",
            "/api/v1/conversations/{conversation_id}",
            "/api/v1/conversations/{conversation_id}/messages",
            "/api/v1/runs",
        }
    )
    await enforce_rate_limit(principal.key_id, desktop_read=desktop_read)
    principal_key_id_var.set(principal.key_id)
    # 认证完成后才知道租户；之后所有查询都会被限制在该租户内。
    set_tenant(principal.tenant_id)
    # 停用的租户立即拒绝，且不区分「不存在」与「已停用」。
    assert_tenant_active(db, principal.tenant_id)
    if memory_principal is not None:
        # 记忆令牌是发给 Claude Code / Cursor 这类终端的窄凭据：只允许访问
        # 记忆 MCP。它带 write:agents，若全站可用就等于把租户写权限交出去。
        if request.url.path != "/api/v1/mcp/memory":
            raise AppError(
                ErrorCode.FORBIDDEN,
                "记忆令牌只能用于 /api/v1/mcp/memory",
                status_code=403,
            )
        principal_var.set(memory_principal)
        return memory_principal
    if grant is not None and impersonation_session is not None:
        # 代操作：不解析「人」也不让成员关系覆盖角色。
        method = request.method.upper()
        path = request.url.path
        if path != "/api/v1/impersonation/end":
            write = method not in {"GET", "HEAD", "OPTIONS"}
            allowed = not write or grant.mode == impersonation.MODE_READ_WRITE
            impersonation.log_request(
                db,
                grant=grant,
                actor=grant.grantor,
                session_id=impersonation_session.id,
                effective_principal=principal.key_id,
                path=path,
                method=method,
                write=write,
                allowed=allowed,
            )
            if not allowed:
                raise AppError(
                    ErrorCode.FORBIDDEN,
                    "只读代操作不能执行写请求",
                    status_code=403,
                )
        principal_var.set(principal)
        return principal
    # 身份解析到「人」：偏好这类个人数据按人存，不按凭据存。
    # 必须在 set_tenant 之后——查人、查密钥都受租户过滤保护。
    principal = resolve_principal_user(db, principal)
    # 服务端语言偏好 > 请求头 > 默认中文。
    # 必须在解析出「人」之后——偏好按人存（services/identity/preferences.py）。
    apply_preference_locale(db, principal.user_id)
    # 成员关系可以覆盖凭据里的角色（平台按租户授权）。
    principal = resolve_membership(db, principal)
    principal_var.set(principal)
    return principal


def require_permission(permission: str):
    """依赖工厂：要求当前身份具备某个权限点。"""

    async def dependency(principal: Principal = Depends(get_principal)) -> Principal:
        if not principal.can(permission):
            raise AppError(
                ErrorCode.FORBIDDEN,
                f"当前角色 {principal.role} 无权执行该操作（需要 {permission}）",
                status_code=403,
            )
        return principal

    return dependency


def require_platform_admin(principal: Principal = Depends(get_principal)) -> Principal:
    """依赖：要求当前身份是**平台超管**。

    平台超管**不随角色自动获得**，必须同时满足两条：

    - 凭据带 `platform_admin` 标记——它只能由引导流程或运维直接改库授予，
      仓库里没有任何 API 能写它；
    - 租户内角色是 admin。

    少任何一条都拒绝。跨租户的面（用量聚合、插件市场、MCP 服务器安装）
    一律走这里，避免每个路由各写一遍判定而漏掉一条。
    """

    if not principal.platform_admin or principal.role != "admin":
        raise AppError(
            ErrorCode.FORBIDDEN,
            "该操作仅限平台超管",
            status_code=403,
        )
    return principal


def principal_actor(principal: Principal) -> str:
    """审计里的操作主体。"""
    return "anonymous" if principal.is_anonymous else f"key:{principal.key_id}"

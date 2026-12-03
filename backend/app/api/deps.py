"""鉴权依赖：解析凭据 → 得到 Principal → 校验权限点。"""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Header
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.i18n import apply_preference_locale
from app.core.oidc import looks_like_jwt, principal_from_token
from app.core.request_context import principal_key_id_var
from app.core.security import ANONYMOUS_ADMIN, Principal, looks_like_session_token, principal_for
from app.core.tenancy import set_tenant
from app.db.session import get_db
from app.services.api_keys import ApiKeyService
from app.services.password_auth import PasswordAuthService
from app.services.rate_limit import enforce_rate_limit
from app.services.tenants import assert_tenant_active, resolve_membership
from app.services.users import resolve_principal_user


def _extract_key(authorization: str | None, x_api_key: str | None) -> str | None:
    if x_api_key and x_api_key.strip():
        return x_api_key.strip()
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip() or None
    return None


async def authenticate_credentials(raw: str | None, db: Session) -> Principal:
    """凭据 → 身份。

    HTTP 路由（`get_principal`）与 WebSocket 握手（`app/services/ws_auth.py`）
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
    authenticated = ApiKeyService(db).authenticate(raw)
    if authenticated is None:
        raise AppError(ErrorCode.UNAUTHORIZED, "API Key 无效或已停用", status_code=401)
    return authenticated


async def get_principal(
    authorization: Annotated[str | None, Header()] = None,
    x_api_key: Annotated[str | None, Header()] = None,
    db: Session = Depends(get_db),
) -> Principal:
    """解析请求身份，并做每密钥的请求限流。认证关闭时退化为匿名管理员（仅限本地开发）。

    凭据带两个点就按 JWT（OIDC）处理，否则按 API Key 查库：
    我们自己的 API Key 形如 `oak_xxx`，不含点，两者不会混淆。
    """
    principal = await authenticate_credentials(_extract_key(authorization, x_api_key), db)
    # 认证通过后才限流：拿不到身份的请求没必要占用桶。
    await enforce_rate_limit(principal.key_id)
    principal_key_id_var.set(principal.key_id)
    # 认证完成后才知道租户；之后所有查询都会被限制在该租户内。
    set_tenant(principal.tenant_id)
    # 停用的租户立即拒绝，且不区分「不存在」与「已停用」。
    assert_tenant_active(db, principal.tenant_id)
    # 身份解析到「人」：偏好这类个人数据按人存，不按凭据存。
    # 必须在 set_tenant 之后——查人、查密钥都受租户过滤保护。
    principal = resolve_principal_user(db, principal)
    # 服务端语言偏好 > 请求头 > 默认中文。
    # 必须在解析出「人」之后——偏好按人存（services/preferences.py）。
    apply_preference_locale(db, principal.user_id)
    # 成员关系可以覆盖凭据里的角色（平台按租户授权）。
    principal = resolve_membership(db, principal)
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

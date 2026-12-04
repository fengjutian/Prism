"""WebSocket 握手的鉴权与 Origin 校验。

## 为什么必须单独写一遍

WebSocket 握手**不经过** HTTP 那套中间件与依赖注入：

- `app/api/middleware.py` 的 `RequestContextMiddleware` 是**纯 ASGI**，
  `scope["type"] != "http"` 直接透传 → WS 连接没有 request_id、没有访问日志，
  租户 contextvar 也不会被 reset；
- `CORSMiddleware` 同样只管 http scope → **WS 握手不受 CORS 保护**，
  必须自己校验 `Origin`，否则任意站点都能对本机 WS 发起连接。

所以本模块只做两件事：**校验来源**、**解析身份**。
租户落地、访问日志与 contextvar 的收尾由调用方（`app/api/v1/integrations/ws.py`）
按连接的完整生命周期负责。

## 关闭码

握手被拒时用 RFC 6455 的关闭码（`1008` 策略违规；`4400-4999` 是应用私有段）：

| 码 | 含义 |
|---|---|
| `1008` | 策略拒绝：功能开关关闭、Origin 不可信、凭据缺失或无效 |
| `4403` | 权限不足：身份有效，但没有这个操作需要的权限点 |
| `4404` | 资源不存在（含跨租户——不泄露「该 id 是否存在」） |
| `4429` | 触发限流 |
"""

from __future__ import annotations

import re

from sqlalchemy.orm import Session

from app.api.deps import authenticate_credentials
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.i18n import apply_preference_locale
from app.core.request_context import principal_key_id_var, principal_var
from app.core.security import Principal
from app.core.tenancy import set_tenant
from app.services.governance.rate_limit import enforce_rate_limit
from app.services.identity.tenants import assert_tenant_active, resolve_membership
from app.services.identity.users import resolve_principal_user

# 握手被拒的关闭码。
WS_CLOSE_POLICY = 1008
WS_CLOSE_FORBIDDEN = 4403
WS_CLOSE_NOT_FOUND = 4404
WS_CLOSE_RATE_LIMITED = 4429


def origin_allowed(origin: str | None) -> bool:
    """握手来源是否可信。

    - **没有 `Origin` 头 → 放行**。浏览器发起的 WebSocket 握手一定带
      `Origin`；没有它的只可能是 CLI、桌面壳、服务端调用这类非浏览器客户端，
      它们不受「跨站页面发起连接」这一类攻击影响。
    - **有 `Origin` → 必须命中** `settings.cors_origins` 白名单
      或 `settings.cors_origin_regex`（与 HTTP 的 CORS 同一份配置，
      免得两处白名单各说各话）。

    判定口径与 Starlette 的 `CORSMiddleware` 一致（整串匹配，不是前缀匹配）。
    """
    if not origin:
        return True
    if origin in settings.cors_origin_list:
        return True
    pattern = settings.cors_origin_regex
    if pattern and re.fullmatch(pattern, origin):
        return True
    return False


def close_code_for(error: AppError) -> int:
    """把业务错误映射成握手关闭码。"""
    if error.status_code == 403:
        return WS_CLOSE_FORBIDDEN
    if error.status_code == 404:
        return WS_CLOSE_NOT_FOUND
    if error.status_code == 429:
        return WS_CLOSE_RATE_LIMITED
    return WS_CLOSE_POLICY


async def authenticate_ws(raw: str | None, db: Session) -> Principal:
    """凭据 → 身份（WebSocket 版）。

    与 HTTP 的 `get_principal` 共用 `authenticate_credentials`（三路分流：
    session token / JWT / API Key），差别只在**收尾方式**：
    HTTP 在依赖里限流与落地租户，WS 在握手时做，连接断开后由路由层收尾。

    失败时抛 `AppError`（401/403/429），由调用方翻译成关闭码。
    """
    principal = await authenticate_credentials(raw, db)
    # 认证通过后才限流：拿不到身份的连接没必要占用桶。
    await enforce_rate_limit(principal.key_id)
    principal_key_id_var.set(principal.key_id)
    # 认证完成后才知道租户；之后所有查询都会被限制在该租户内。
    set_tenant(principal.tenant_id)
    # 停用的租户立即拒绝，且不区分「不存在」与「已停用」。
    assert_tenant_active(db, principal.tenant_id)
    # 身份解析到「人」：偏好这类个人数据按人存，不按凭据存。
    principal = resolve_principal_user(db, principal)
    # 服务端语言偏好 > 请求头 > 默认中文。
    apply_preference_locale(db, principal.user_id)
    # 成员关系可以覆盖凭据里的角色（平台按租户授权）。
    principal = resolve_membership(db, principal)
    principal_var.set(principal)
    return principal


def require_ws_permission(principal: Principal, permission: str) -> None:
    """WS 上没有 `Depends(require_permission)`，权限点要自己判。

    失败抛 `AppError`（403），由调用方翻译成 `WS_CLOSE_FORBIDDEN`。
    """
    if not principal.can(permission):
        raise AppError(
            ErrorCode.FORBIDDEN,
            f"当前角色 {principal.role} 无权执行该操作（需要 {permission}）",
            status_code=403,
        )

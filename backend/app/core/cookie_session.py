"""SSO Cookie 会话 + CSRF 防护。

## 为什么这两个必须同批做

浏览器里放 token 的老做法是 `sessionStorage`（`frontend/src/api.ts` 的 `tokenStore`）：
**JS 读得到**，所以一次 XSS 就能把 token 偷走。

Cookie 的好处是 `HttpOnly`——JS 读不到，XSS 偷不走。
但代价是：**浏览器会自动带上 cookie**。于是任何第三方站点都能用用户的 cookie
向本平台发写请求——这就是 CSRF。

所以：**只上 cookie 不上 CSRF 是负收益**（把「XSS 偷 token」换成「任意站点能写」）。
两者由**同一个开关** `COOKIE_SESSION_ENABLED` 控制。

## 凭据优先级

**Authorization 头 > X-API-Key 头 > Cookie**

现有客户端（`sdk/python` 的 Bearer、CLI）**完全不受影响**——
它们走的是头，不受 cookie 影响，也不受 CSRF 校验影响。

## CSRF 校验只针对「cookie 认证的写请求」

- 用**头**认证的请求 → 不是浏览器自动发的，**不校验 CSRF**；
- 用 **cookie** 认证的请求 + **安全方法**（GET/HEAD/OPTIONS/TRACE）→ 不校验；
- 用 **cookie** 认证的请求 + **写方法**（POST/PUT/PATCH/DELETE）→
  必须带 `X-CSRF-Token` 头，且与 `csrf_token` cookie **逐字节相等**。

用的是**双提交 token**（double submit）：
`csrf_token` cookie **必须能被 JS 读到**（所以它**不是** HttpOnly），
前端从 `document.cookie` 里取出来放进 `X-CSRF-Token` 头。
攻击者的站点读不到本域的 cookie，所以伪造不出这个头。

## SameSite 用 Lax 而不是 Strict

OIDC 回调是**跨站导航**（302 落地）。`SameSite=Strict` 会让 cookie 在
302 落地那一步**不被携带**，登录就白做了。`Lax` 只在「跨站 POST」时不带，
而 OIDC 回调是 GET——刚好够用。

## 放在哪

校验放在 `app/api/deps.py`（那里已经有 `Request`，能同时读头与 cookie）。
**不写纯 ASGI 中间件**：仓库有 SSE 端点，`BaseHTTPMiddleware` 会把它缓冲坏
（见 `app/api/middleware.py` 的模块说明）。
"""

from __future__ import annotations

import secrets
from typing import Any

from fastapi import Request, Response
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.services.identity.password_auth import PasswordAuthService

# 会话 cookie 的名字
SESSION_COOKIE_NAME = "session"
# CSRF token cookie 的名字。**不能是 HttpOnly**——前端要读它放进请求头。
CSRF_COOKIE_NAME = "csrf_token"
# 前端回传 CSRF token 的头
CSRF_HEADER_NAME = "x-csrf-token"

# 安全方法：这些方法不会改变状态，不需要 CSRF token。
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "TRACE"})


def cookie_enabled() -> bool:
    """Cookie 会话是否开启（与 CSRF 同一个开关）。"""
    return bool(settings.cookie_session_enabled)


def new_csrf_token() -> str:
    """生成一个新的 CSRF token。

    用 `secrets.token_urlsafe`（密码学安全），不是 `uuid4`——
    CSRF token 的熵不够就等于没有防护。
    """
    return secrets.token_urlsafe(32)


def session_cookie_kwargs() -> dict[str, Any]:
    """会话 cookie 的属性。"""
    return {
        "httponly": True,
        "samesite": "lax",
        "path": "/",
        "max_age": max(1, int(settings.password_session_hours)) * 3600,
        # 本地 http 调试时 Secure 会让 cookie 存不住（表现是「登录成功但没身份」）。
        "secure": bool(settings.cookie_secure),
    }


def csrf_cookie_kwargs() -> dict[str, Any]:
    """CSRF token cookie 的属性。

    ⚠️ **故意不是 HttpOnly**：前端要读它放进 `X-CSRF-Token` 头。
    双提交 token 的安全性来自「攻击者的站点读不到本域 cookie」，
    不是来自「JS 读不到」。
    """
    return {
        "httponly": False,
        "samesite": "lax",
        "path": "/",
        "max_age": max(1, int(settings.password_session_hours)) * 3600,
        "secure": bool(settings.cookie_secure),
    }


def set_session_cookies(response: Response, *, session_token: str, csrf_token: str) -> None:
    """登录成功：把会话 cookie 与 CSRF token cookie 一起种下。"""
    response.set_cookie(SESSION_COOKIE_NAME, session_token, **session_cookie_kwargs())
    response.set_cookie(CSRF_COOKIE_NAME, csrf_token, **csrf_cookie_kwargs())


def clear_session_cookies(response: Response) -> None:
    """登出：把两个 cookie 都删掉。"""
    response.delete_cookie(SESSION_COOKIE_NAME, path="/")
    response.delete_cookie(CSRF_COOKIE_NAME, path="/")


def enforce_csrf(request: Request, *, from_cookie: bool) -> None:
    """写请求的 CSRF 校验。

    只对「**用 cookie 认证的**」请求生效：
    用 Authorization / X-API-Key 头认证的请求不是浏览器自动发的，
    攻击者伪造不出来——给它们加 CSRF 要求只会挡住正常的 API 客户端。
    """
    if not from_cookie or not cookie_enabled():
        return
    if request.method.upper() in SAFE_METHODS:
        return
    header_token = (request.headers.get(CSRF_HEADER_NAME) or "").strip()
    cookie_token = (request.cookies.get(CSRF_COOKIE_NAME) or "").strip()
    if not header_token or not cookie_token:
        raise AppError(
            ErrorCode.FORBIDDEN,
            "CSRF 校验失败：缺少 X-CSRF-Token 头或 csrf_token cookie",
            status_code=403,
        )
    if not secrets.compare_digest(header_token, cookie_token):
        raise AppError(
            ErrorCode.FORBIDDEN,
            "CSRF 校验失败：X-CSRF-Token 与 csrf_token cookie 不一致",
            status_code=403,
        )


def revoke_session(db: Session, raw: str) -> bool:
    """按明文令牌撤销会话（登出）。"""
    return PasswordAuthService(db).revoke(raw)

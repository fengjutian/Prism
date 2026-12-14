"""请求上下文中间件：注入 request_id、输出结构化访问日志、开一条 HTTP span。

这里刻意用**纯 ASGI 中间件**而不是 `@app.middleware("http")`：
后者基于 `BaseHTTPMiddleware`，对 `StreamingResponse` 有已知的坑，
而我们已经有 SSE 端点。
"""

from __future__ import annotations

import logging
import time
from uuid import uuid4

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.api.error_handlers import error_response
from app.core.errors import ErrorCode
from app.core.i18n import parse_accept_language
from app.core.request_context import (
    locale_var,
    preference_locale_var,
    principal_key_id_var,
    principal_var,
    request_id_var,
    run_id_var,
)
from app.core.telemetry import span
from app.core.tenancy import reset_tenant, set_tenant

logger = logging.getLogger(__name__)


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = self._header(scope, b"x-request-id") or f"req_{uuid4().hex}"
        request_token = request_id_var.set(request_id)
        run_token = run_id_var.set(None)
        principal_token = principal_key_id_var.set(None)
        actor_token = principal_var.set(None)
        # 每个请求从默认租户开始：即使上一次请求残留了上下文，也不会串租户。
        tenant_token = set_tenant(None)
        # 界面语言：先按 Accept-Language 头解析。服务端偏好里的语言优先级更高，
        # 由鉴权依赖解析出「人」之后写入（见 app/core/i18n.py 的 apply_preference_locale）。
        locale_token = locale_var.set(parse_accept_language(self._header(scope, b"accept-language")))
        preference_token = preference_locale_var.set(None)

        started = time.perf_counter()
        state: dict[str, object] = {"status": 500, "started": False}

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                state["started"] = True
                state["status"] = message["status"]
                MutableHeaders(scope=message)["X-Request-ID"] = request_id
            await send(message)

        with span(
            "http.server",
            **{
                "http.method": scope.get("method"),
                "url.path": scope.get("path"),
                "http.request_id": request_id,
            },
        ) as current:
            try:
                await self.app(scope, receive, send_wrapper)
            except Exception:
                duration_ms = round((time.perf_counter() - started) * 1000, 2)
                logger.exception(
                    "request failed",
                    extra={
                        "fields": {
                            "method": scope.get("method"),
                            "path": scope.get("path"),
                            "status": 500,
                            "duration_ms": duration_ms,
                        }
                    },
                )
                if not state["started"]:
                    # 还没开始写响应，才能改状态码。
                    await error_response(500, ErrorCode.INTERNAL_ERROR, "服务器内部错误")(scope, receive, send)
            else:
                duration_ms = round((time.perf_counter() - started) * 1000, 2)
                logger.info(
                    "request",
                    extra={
                        "fields": {
                            "method": scope.get("method"),
                            "path": scope.get("path"),
                            "status": state["status"],
                            "duration_ms": duration_ms,
                        }
                    },
                )
            finally:
                principal_key_id_var.reset(principal_token)
                principal_var.reset(actor_token)
                run_id_var.reset(run_token)
                reset_tenant(tenant_token)
                request_id_var.reset(request_token)
                # 语言也必须成对 reset：不 reset 会把上一个请求的语言带给下一个。
                preference_locale_var.reset(preference_token)
                locale_var.reset(locale_token)

            status = state["status"]
            if isinstance(status, int):
                current.set_attribute("http.status_code", status)

    @staticmethod
    def _header(scope: Scope, name: bytes) -> str | None:
        for key, value in scope.get("headers", []):
            if key == name:
                return value.decode("latin-1")
        return None

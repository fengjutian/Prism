"""包内异常。

**这里不 import 宿主的 AppError**：包要能独立安装。宿主在自己的边界上
把 `GatewayError` 翻译成自己的错误类型（本仓是 `AppError`），状态码语义
在两边保持一致：401 验签失败、403 签名不对、400 请求体非法、422 缺字段。
"""

from __future__ import annotations

from typing import Any


class GatewayError(Exception):
    """可翻译成 HTTP 错误的失败。"""

    def __init__(
        self,
        message: str,
        *,
        status_code: int = 400,
        code: str = "gateway_error",
        details: Any | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code
        self.details = details
        self.headers = headers


class BadRequest(GatewayError):
    def __init__(self, message: str, **kwargs: Any) -> None:
        kwargs.setdefault("status_code", 400)
        kwargs.setdefault("code", "bad_request")
        super().__init__(message, **kwargs)


class Unauthorized(GatewayError):
    def __init__(self, message: str, **kwargs: Any) -> None:
        kwargs.setdefault("status_code", 401)
        kwargs.setdefault("code", "unauthorized")
        super().__init__(message, **kwargs)


class Forbidden(GatewayError):
    def __init__(self, message: str, **kwargs: Any) -> None:
        kwargs.setdefault("status_code", 403)
        kwargs.setdefault("code", "forbidden")
        super().__init__(message, **kwargs)


class ConfigError(GatewayError):
    """平台配置不合法（缺字段、格式不对）。绝不回显提交的凭据原文。"""

    def __init__(self, message: str, **kwargs: Any) -> None:
        kwargs.setdefault("status_code", 422)
        kwargs.setdefault("code", "invalid_config")
        super().__init__(message, **kwargs)


class DeliveryError(RuntimeError):
    """回复 / 推送投递失败。

    只携带平台返回的错误码与安全描述：**不能**把请求 URL 或响应原文塞进
    message——微信公众号的 access_token 就在查询串里。
    """

    def __init__(self, message: str, *, code: str | int | None = None) -> None:
        super().__init__(message)
        self.code = code


class BusyError(RuntimeError):
    """并发闸门已满。

    宿主应该把它翻译成 503 + `Retry-After`：**不是** 200 丢弃——
    平台会重试，丢消息比慢更糟。
    """

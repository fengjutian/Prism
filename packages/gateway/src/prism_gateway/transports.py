"""出站 HTTP 与 access_token 缓存。

平台回调只给 5 秒（微信更严格），所以入站一律先回 200，再由后台跑 Agent
并主动推送。主动推送需要企业微信 / 公众号的 access_token，这里做一个
**进程内**缓存：自托管单实例足够；多实例各拿各的 token，微信允许。

刻意不记录请求 URL：公众号 token 在查询串里，异常信息一旦带 URL 就会泄露。

超时由宿主用 `configure()` 设置：包不读环境变量，也不 import 宿主的 settings。
"""

from __future__ import annotations

import time
from typing import Any

import httpx

from prism_gateway.errors import DeliveryError

# token 提前 5 分钟过期，避免临界点上的 42001（token expired）。
_TOKEN_SAFETY_SECONDS = 300
_tokens: dict[str, tuple[str, float]] = {}

# 宿主在启动时改这个值；默认值与后端现状一致。
_DEFAULT_TIMEOUT_SECONDS = 10.0


def configure(*, timeout_seconds: float | None = None) -> None:
    """宿主注入出站超时。`None` 表示保持当前值。"""
    global _DEFAULT_TIMEOUT_SECONDS
    if timeout_seconds is not None:
        _DEFAULT_TIMEOUT_SECONDS = float(timeout_seconds)


def clear_token_cache() -> None:
    """测试用：清空 token 缓存。"""
    _tokens.clear()


async def _request_json(
    method: str,
    url: str,
    *,
    params: dict[str, Any] | None = None,
    json_body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    timeout = _DEFAULT_TIMEOUT_SECONDS
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.request(method, url, params=params, json=json_body, headers=headers)
    except httpx.HTTPError as exc:
        # 只留异常类型：异常字符串里可能带完整 URL。
        raise DeliveryError(f"请求平台失败（{type(exc).__name__}）") from exc

    if response.status_code >= 400:
        detail = f"平台返回 HTTP {response.status_code}"
        try:
            body = response.json()
        except ValueError:
            body = None
        if isinstance(body, dict):
            message = body.get("errmsg") or body.get("message")
            if message:
                detail = f"{detail}：{str(message)[:200]}"
        raise DeliveryError(detail, code=response.status_code)
    try:
        data = response.json()
    except ValueError as exc:
        raise DeliveryError("平台返回的不是 JSON") from exc
    if not isinstance(data, dict):
        raise DeliveryError("平台返回的 JSON 不是对象")
    return data


def _platform_error(data: dict[str, Any], operation: str) -> DeliveryError:
    code = data.get("errcode", data.get("code"))
    message = str(data.get("errmsg") or data.get("message") or data.get("msg") or "unknown error")
    return DeliveryError(f"{operation}失败：{message}", code=code)


async def access_token(
    cache_key: str,
    url: str,
    *,
    params: dict[str, str] | None = None,
    json_body: dict[str, Any] | None = None,
    token_field: str = "access_token",
    expires_field: str = "expires_in",
    operation: str,
) -> str:
    """取 access_token（带缓存）。

    企业微信/公众号是 GET + `access_token`/`expires_in`；钉钉是 POST +
    `accessToken`/`expireIn`。字段名由调用方指定，缓存键也由调用方给，
    避免不同 app 互相覆盖。
    """
    now = time.monotonic()
    cached = _tokens.get(cache_key)
    if cached is not None and cached[1] > now:
        return cached[0]

    data = await _request_json(
        "POST" if json_body is not None else "GET",
        url,
        params=params,
        json_body=json_body,
    )
    code = data.get("errcode", data.get("code"))
    if code not in (None, 0, "0"):
        raise _platform_error(data, operation)
    token = str(data.get(token_field) or "")
    if not token:
        raise DeliveryError(f"{operation}没有返回 {token_field}")
    try:
        expires_in = int(data.get(expires_field) or 3600)
    except (TypeError, ValueError):
        expires_in = 3600
    ttl = max(60, expires_in - _TOKEN_SAFETY_SECONDS)
    _tokens[cache_key] = (token, now + ttl)
    return token


def invalidate(cache_key: str) -> None:
    _tokens.pop(cache_key, None)


def is_token_error(code: Any) -> bool:
    """企业微信/公众号 token 失效的常见错误码。"""
    try:
        return int(code) in {40014, 42001}
    except (TypeError, ValueError):
        return False


async def post_json(
    url: str,
    payload: dict[str, Any],
    *,
    headers: dict[str, str] | None = None,
    operation: str = "请求平台",
) -> dict[str, Any]:
    data = await _request_json("POST", url, json_body=payload, headers=headers)
    code = data.get("errcode", data.get("code"))
    if code not in (None, 0):
        raise _platform_error(data, operation)
    return data


async def get_bytes(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    params: dict[str, Any] | None = None,
) -> tuple[bytes, str]:
    """下载媒体字节；平台返回 JSON 错误时转成 DeliveryError。

    媒体接口不保证返回 JSON，所以这里不走 `_request_json`。
    """
    timeout = _DEFAULT_TIMEOUT_SECONDS
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.get(url, params=params, headers=headers)
    except httpx.HTTPError as exc:
        raise DeliveryError(f"下载平台媒体失败（{type(exc).__name__}）") from exc
    if response.status_code >= 400:
        raise DeliveryError(f"下载平台媒体失败：HTTP {response.status_code}")
    content_type = response.headers.get("content-type", "").split(";", 1)[0].strip()
    if content_type == "application/json":
        try:
            body = response.json()
        except ValueError:
            body = None
        if isinstance(body, dict):
            raise _platform_error(body, "下载平台媒体")
    return response.content, content_type


async def send_text(
    url: str,
    payload: dict[str, Any],
    *,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    operation: str = "发送回复",
) -> None:
    data = await _request_json("POST", url, params=params, json_body=payload, headers=headers)
    code = data.get("errcode", data.get("code"))
    if code not in (None, 0):
        raise _platform_error(data, operation)

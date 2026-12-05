"""HTTP 节点：带 SSRF 防护的同步请求。

安全边界
--------
* 只允许 http / https；
* 默认拒绝环回、私网、链路本地（含云元数据 169.254.169.254）、保留与组播地址；
* 禁止跳转（`follow_redirects=False`）：否则一个公网 URL 可以 302 到 127.0.0.1；
* URL 里不允许带 userinfo（`user:pass@host`），避免把凭据写进日志；
* 可选主机白名单 `WORKFLOW_HTTP_ALLOWED_HOSTS`；为空时允许所有公网主机；
* 响应按 `max_response_bytes` 截断，请求头限制长度。

DNS 重绑定只能做到「解析结果里任一地址是私网就拒绝」；要彻底防住需要固定解析
结果再直连 IP。当前实现与平台其他出网点位保持同一档：先解析、按解析结果判定。
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import socket
from typing import Any
from urllib.parse import urlparse

import httpx

from app.core.config import settings
from app.core.errors import AppError

_BLOCKED_REQUEST_HEADERS = {"host", "content-length", "transfer-encoding"}


class HttpPolicyError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _allowed_host(host: str, allowed: list[str]) -> bool:
    if not allowed:
        return True
    lowered = host.lower().rstrip(".")
    return any(lowered == item or lowered.endswith(f".{item}") for item in allowed)


def _is_private_address(value: str) -> bool:
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return True
    return (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_reserved
        or address.is_multicast
        or address.is_unspecified
    )


async def _resolve(host: str, port: int) -> list[str]:
    def lookup() -> list[str]:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        return [info[4][0] for info in infos]

    try:
        return await asyncio.to_thread(lookup)
    except OSError as exc:
        raise HttpPolicyError("http_unresolvable", f"无法解析主机 {host}") from exc


async def fetch_http(
    *,
    url: str,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    body: Any = None,
    timeout_seconds: float = 10.0,
    max_response_bytes: int = 0,
    transport: httpx.AsyncBaseTransport | None = None,
    check_dns: bool = True,
    # 主机白名单的**另一个来源**：工作流节点用 WORKFLOW_HTTP_ALLOWED_HOSTS，
    # 联网工具用 WEB_ALLOWED_HOSTS。None = 沿用工作流配置（行为不变）。
    allowed_hosts: str | None = None,
) -> dict[str, Any]:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise HttpPolicyError("http_blocked", "URL 只允许 http / https")
    if not parsed.hostname:
        raise HttpPolicyError("http_blocked", "URL 缺少主机")
    if parsed.username or parsed.password:
        raise HttpPolicyError("http_blocked", "URL 不允许包含用户名/密码")
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    raw_allowed = (
        settings.workflow_http_allowed_hosts if allowed_hosts is None else allowed_hosts
    )
    allowed = [
        item.strip().lower().rstrip(".")
        for item in raw_allowed.split(",")
        if item.strip()
    ]
    if not _allowed_host(parsed.hostname, allowed):
        raise HttpPolicyError("http_blocked", f"主机不在白名单：{parsed.hostname}")

    addresses = await _resolve(parsed.hostname, port) if check_dns else []
    if not settings.workflow_http_allow_private:
        for address in addresses:
            if _is_private_address(address):
                raise HttpPolicyError("http_blocked", "目标解析到私网/环回地址，已拒绝")

    request_headers = {
        key: value
        for key, value in (headers or {}).items()
        if key.lower() not in _BLOCKED_REQUEST_HEADERS
    }
    request_headers.setdefault("User-Agent", "agent-platform-workflow/1.0")
    limit = max_response_bytes or settings.workflow_http_max_response_bytes

    payload: dict[str, Any] = {}
    if body is not None and method not in ("GET", "HEAD"):
        if isinstance(body, dict | list):
            payload["json"] = body
        else:
            payload["content"] = str(body)

    try:
        async with (
            httpx.AsyncClient(
                timeout=timeout_seconds, follow_redirects=False, transport=transport
            ) as client,
            client.stream(method, url, headers=request_headers, **payload) as response,
        ):
            chunks: list[bytes] = []
            total = 0
            async for chunk in response.aiter_bytes():
                remaining = limit + 1 - total
                if remaining <= 0:
                    break
                chunks.append(chunk[:remaining])
                total += min(len(chunk), remaining)
                if total > limit:
                    break
            raw = b"".join(chunks)
    except httpx.TimeoutException as exc:
        raise HttpPolicyError("http_timeout", f"HTTP 请求超时（{timeout_seconds}s）") from exc
    except httpx.HTTPError as exc:
        raise HttpPolicyError("http_error", f"HTTP 请求失败：{exc}") from exc
    except AppError:
        raise

    truncated = len(raw) > limit
    if truncated:
        raw = raw[:limit]
    text = raw.decode("utf-8", errors="replace")
    return {
        "status": response.status_code,
        "ok": 200 <= response.status_code < 300,
        "headers": {
            key: value
            for key, value in response.headers.items()
            if key.lower() in ("content-type", "content-length", "location", "retry-after")
        },
        "text": text,
        "bytes": len(raw),
        "truncated": truncated,
        "url": str(response.url),
    }


def dumps_body(value: Any) -> str:
    """给测试/日志用的稳定序列化，不参与请求构造。"""
    return json.dumps(value, ensure_ascii=False, default=str)

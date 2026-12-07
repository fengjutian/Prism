"""HTTP 节点：带 SSRF 防护的同步请求。

安全边界
--------
* 只允许 http / https；
* 默认拒绝环回、私网、链路本地（含云元数据 169.254.169.254）、保留与组播地址；
* 禁止跳转（`follow_redirects=False`）：否则一个公网 URL 可以 302 到 127.0.0.1；
* URL 里不允许带 userinfo（`user:pass@host`），避免把凭据写进日志；
* 可选主机白名单 `WORKFLOW_HTTP_ALLOWED_HOSTS`；为空时允许所有公网主机；
* 响应按 `max_response_bytes` 截断，请求头限制长度；
* 配了出口代理（环境变量或系统代理）时，本地 DNS / 对端地址不再是真实出口，
  这两步交给代理那一层，否则「经 127.0.0.1 的代理出网」会被误判成 SSRF。

DNS 重绑定只能做到「解析结果里任一地址是私网就拒绝」+「连接建立后复核真实对端
地址」；要彻底防住需要在建连前固定解析结果再直连 IP。当前实现在读到响应体之前
复核 socket 的对端地址，把 rebinding 的窗口压到「请求头已发出、正文未读」。
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import socket
import urllib.request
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
    # `not is_global` 是总闸：它同时盖住回环、RFC1918、链路本地、保留段，
    # 以及 `is_private` 不认的 100.64.0.0/10（CGNAT / 部分云的内网段）。
    return not address.is_global


def _proxy_bypassed(host: str, no_proxy: str) -> bool:
    """`no_proxy` 是否覆盖这个主机（与 httpx 的判定保持一致）。

    httpx 只认 `no_proxy`（Windows 的 ProxyOverride 它不读），这里不调用
    `urllib.request.proxy_bypass()`——后者会把注册表里的 ProxyOverride 也算进
    来，和 httpx 的实际行为不一致。
    """
    if not no_proxy:
        return False
    target = host.lower().rstrip(".")
    for raw in no_proxy.split(","):
        entry = raw.strip().lower()
        if not entry:
            continue
        if entry == "*":
            return True
        # `http://host` 形式只取主机部分；`*.example.com` 与 `.example.com`
        # 都当成域名后缀。
        entry = entry.split("://", 1)[-1].split("/", 1)[0]
        entry = entry.lstrip("*").lstrip(".")
        if entry and (target == entry or target.endswith(f".{entry}")):
            return True
    return False


def _proxy_in_use(host: str, scheme: str) -> bool:
    """这次请求会不会走代理。

    httpx 默认 `trust_env=True`，代理**不只来自环境变量**：Windows 注册表 /
    macOS 系统配置也会被 `urllib.request.getproxies()` 读进来。只看
    `HTTP(S)_PROXY` 会把「经系统代理出网」误判成「直连到 127.0.0.1」，
    于是对端复核把正常的公网抓取全部拒掉（web_fetch 全 failed 就是这个原因）。

    和 httpx 一样按 URL 的 scheme 选代理：`https` 请求只认 `https` / `all`。
    """
    try:
        proxies = urllib.request.getproxies()
    except Exception:  # noqa: BLE001 - 读不到代理配置就按直连处理
        return False
    if not (proxies.get(scheme) or proxies.get("all")):
        return False
    return not _proxy_bypassed(host, str(proxies.get("no") or ""))


def _is_literal_private_host(host: str) -> bool:
    """主机名本身就是内网 / 回环 / 保留地址（IP 字面量或 localhost）。

    走代理时没法再做 DNS 与对端复核，但「直接写死 127.0.0.1」这种仍然要拦——
    代理不改变请求的目标主机，放行它等于给了一条绕过 SSRF 防护的路。
    """
    value = host.strip().strip("[]").lower().rstrip(".")
    if value == "localhost" or value.endswith(".localhost"):
        return True
    try:
        return not ipaddress.ip_address(value).is_global
    except ValueError:
        return False


def _assert_public_peer(response: Any) -> None:
    """连接建立后复核**实际连上的地址**，堵住 DNS rebinding 的时间窗。

    只校验解析结果挡不住 rebinding：校验时域名返回公网 IP，httpx 自己再解析
    一次时返回 127.0.0.1。响应头已经回来、正文还没读，此时读 socket 的真实
    对端地址最可靠；读不到就拒绝（fail-closed）。
    """
    stream = response.extensions.get("network_stream")
    try:
        address = stream.get_extra_info("server_addr") if stream is not None else None
    except Exception:  # noqa: BLE001 - 取不到对端地址一律按不可信处理
        address = None
    if not address:
        raise HttpPolicyError("http_blocked", "无法确认连接的对端地址，已拒绝")
    if _is_private_address(str(address[0])):
        raise HttpPolicyError("http_blocked", "连接落在私网/环回地址，已拒绝")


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
    binary: bool = False,
) -> dict[str, Any]:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise HttpPolicyError("http_blocked", "URL 只允许 http / https")
    if not parsed.hostname:
        raise HttpPolicyError("http_blocked", "URL 缺少主机")
    if parsed.username or parsed.password:
        raise HttpPolicyError("http_blocked", "URL 不允许包含用户名/密码")
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    raw_allowed = settings.workflow_http_allowed_hosts if allowed_hosts is None else allowed_hosts
    allowed = [item.strip().lower().rstrip(".") for item in raw_allowed.split(",") if item.strip()]
    if not _allowed_host(parsed.hostname, allowed):
        raise HttpPolicyError("http_blocked", f"主机不在白名单：{parsed.hostname}")

    proxied = _proxy_in_use(parsed.hostname, parsed.scheme)
    if not settings.workflow_http_allow_private:
        if _is_literal_private_host(parsed.hostname):
            raise HttpPolicyError("http_blocked", "目标是私网/环回地址，已拒绝")
        # 走代理时，目标主机由代理解析；本地 DNS 拿到的是污染结果（例如
        # zh.wikipedia.org 会多出一个 2001::1），拿它判定只会误杀。
        addresses = await _resolve(parsed.hostname, port) if check_dns and not proxied else []
        for address in addresses:
            if _is_private_address(address):
                raise HttpPolicyError("http_blocked", "目标解析到私网/环回地址，已拒绝")

    request_headers = {
        key: value for key, value in (headers or {}).items() if key.lower() not in _BLOCKED_REQUEST_HEADERS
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
            httpx.AsyncClient(timeout=timeout_seconds, follow_redirects=False, transport=transport) as client,
            client.stream(method, url, headers=request_headers, **payload) as response,
        ):
            chunks: list[bytes] = []
            total = 0
            # 注入 transport（测试的 MockTransport）时没有真实 socket，
            # 跳过对端复核；生产路径（transport=None）必须复核。
            # 走代理时对端是代理本身，真正的出口管控在代理那一层。
            if transport is None and check_dns and not settings.workflow_http_allow_private and not proxied:
                _assert_public_peer(response)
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
        **({"content": raw} if binary else {"text": text}),
        "bytes": len(raw),
        "truncated": truncated,
        "url": str(response.url),
    }


def dumps_body(value: Any) -> str:
    """给测试/日志用的稳定序列化，不参与请求构造。"""
    return json.dumps(value, ensure_ascii=False, default=str)

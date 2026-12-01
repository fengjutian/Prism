"""出口代理测试：白名单判定纯函数 + 本地假上游端到端。

不依赖 Docker、不依赖外网：端到端用例把假上游绑在 127.0.0.1，用一条显式
CIDR 规则（127.0.0.0/8）放行它 —— 既能跑通链路，又符合「环回默认拒绝」
的安全语义。
"""

from __future__ import annotations

import asyncio
import socket

import pytest

from app.services.egress_proxy import (
    EgressProxy,
    ProxyConfig,
    evaluate_target,
    is_allowed,
    is_internal_ip,
    parse_allowlist,
    parse_allowed_ports,
    resolve_target_ip,
)

# ---------------------------------------------------------------------------
# 规则语义
# ---------------------------------------------------------------------------


def test_exact_host_matches_only_itself():
    rules = parse_allowlist("api.example.com")
    assert is_allowed("api.example.com", 443, rules, {443}) is True
    assert is_allowed("sub.api.example.com", 443, rules, {443}) is False
    assert is_allowed("example.com", 443, rules, {443}) is False


def test_exact_host_is_case_insensitive():
    rules = parse_allowlist("API.Example.COM")
    assert is_allowed("api.example.com", 443, rules, {443}) is True
    assert is_allowed("Api.Example.Com", 443, rules, {443}) is True


def test_suffix_rule_matches_subdomains_but_not_bare_domain():
    rules = parse_allowlist(".example.com")
    assert is_allowed("a.example.com", 443, rules, {443}) is True
    assert is_allowed("a.b.example.com", 443, rules, {443}) is True
    assert is_allowed("example.com", 443, rules, {443}) is False


def test_cidr_rule_matches_resolved_ip():
    rules = parse_allowlist("10.0.0.0/8")
    assert is_allowed("10.1.2.3", 443, rules, {443}) is True
    assert is_allowed("11.1.2.3", 443, rules, {443}) is False


def test_empty_allowlist_denies_everything():
    rules = parse_allowlist("")
    assert is_allowed("api.example.com", 443, rules, {443}) is False


# ---------------------------------------------------------------------------
# 端口规则
# ---------------------------------------------------------------------------


def test_host_without_port_only_allows_configured_ports():
    rules = parse_allowlist("api.example.com")
    assert is_allowed("api.example.com", 443, rules, {443}) is True
    assert is_allowed("api.example.com", 8443, rules, {443}) is False


def test_host_with_explicit_port_requires_that_port():
    rules = parse_allowlist("api.example.com:8443")
    assert is_allowed("api.example.com", 8443, rules, {443, 8443}) is True
    assert is_allowed("api.example.com", 443, rules, {443, 8443}) is False


def test_allowed_ports_gate_applies_to_cidr_rules():
    rules = parse_allowlist("10.0.0.0/8")
    assert is_allowed("10.0.0.5", 443, rules, {443}) is True
    assert is_allowed("10.0.0.5", 8080, rules, {443}) is False


def test_parse_allowed_ports_ignores_garbage():
    assert parse_allowed_ports("80,443") == frozenset({80, 443})
    assert parse_allowed_ports(" 80 , abc , 443 ") == frozenset({80, 443})
    assert parse_allowed_ports("") == frozenset()
    assert parse_allowed_ports("99999") == frozenset()


# ---------------------------------------------------------------------------
# 内部地址默认拒绝
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "ip",
    ["127.0.0.1", "10.0.0.5", "192.168.1.1", "172.16.0.1", "169.254.169.254", "::1", "fe80::1"],
)
def test_internal_ips_are_rejected_by_default(ip):
    assert is_internal_ip(ip) is True
    rules = parse_allowlist("example.com")
    assert is_allowed(ip, 443, rules, {443}) is False


def test_cloud_metadata_endpoint_is_rejected_by_default():
    """169.254.169.254 是链路本地，属于云厂商元数据服务，必须默认拒绝。"""
    rules = parse_allowlist("example.com,.example.com,10.0.0.0/8")
    decision = evaluate_target("169.254.169.254", 80, rules, {80}, ["169.254.169.254"])
    assert decision.allowed is False
    assert decision.reason == "internal-address"


def test_explicit_cidr_rule_allows_internal_ip():
    rules = parse_allowlist("127.0.0.0/8")
    decision = evaluate_target("127.0.0.1", 8080, rules, {8080}, ["127.0.0.1"])
    assert decision.allowed is True
    assert decision.target_ips == ("127.0.0.1",)


def test_public_ip_needs_a_matching_rule():
    rules = parse_allowlist("api.example.com")
    decision = evaluate_target("api.example.com", 443, rules, {443}, ["93.184.216.34"])
    assert decision.allowed is True
    assert decision.target_ips == ("93.184.216.34",)


def test_dns_rebinding_to_internal_ip_is_rejected():
    """主机名规则命中，但解析结果落在环回段时必须拒绝（防 DNS rebinding）。"""
    rules = parse_allowlist("api.example.com")
    decision = evaluate_target("api.example.com", 443, rules, {443}, ["127.0.0.1"])
    assert decision.allowed is False
    assert decision.reason == "internal-address"


def test_failed_resolution_is_rejected():
    rules = parse_allowlist("api.example.com")
    decision = evaluate_target("api.example.com", 443, rules, {443}, [])
    assert decision.allowed is False
    assert decision.reason == "no-resolved-ip"


def test_unresolvable_host_returns_no_ips():
    assert resolve_target_ip("this-host-does-not-exist.invalid") == []


def test_public_host_resolves_to_public_ip():
    ips = resolve_target_ip("example.com")
    assert ips
    assert all(not is_internal_ip(ip) for ip in ips)


# ---------------------------------------------------------------------------
# 端到端：本地假上游 + 代理
# ---------------------------------------------------------------------------


async def _fake_upstream() -> tuple[asyncio.AbstractServer, int]:
    """起一个本地假上游 HTTP 服务，返回 ``(server, port)``。"""

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            request = await reader.readuntil(b"\r\n\r\n")
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            request = b""
        body = b"fake-upstream-ok"
        head = (
            b"HTTP/1.1 200 OK\r\n"
            b"Content-Type: text/plain\r\n"
            b"Content-Length: " + str(len(body)).encode() + b"\r\n"
            b"Connection: close\r\n\r\n"
        )
        writer.write(head + body)
        await writer.drain()
        with contextlib.suppress(Exception):
            writer.close()
            await writer.wait_closed()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    return server, port



async def _proxy_request(proxy_port: int, raw: bytes, timeout: float = 5.0) -> bytes:
    """向代理发一段原始 HTTP 请求，返回完整响应字节。"""
    reader, writer = await asyncio.open_connection("127.0.0.1", proxy_port)
    try:
        writer.write(raw)
        await writer.drain()
        return await asyncio.wait_for(reader.read(), timeout=timeout)
    finally:
        writer.close()
        with contextlib.suppress(Exception):
            await writer.wait_closed()


def _run(coro) -> bytes:
    return asyncio.run(coro)


def test_end_to_end_allowlisted_target_is_forwarded():
    async def scenario() -> bytes:
        upstream, upstream_port = await _fake_upstream()
        proxy = EgressProxy(
            ProxyConfig(
                allowlist="127.0.0.0/8",
                bind="127.0.0.1",
                port=0,
                allowed_ports=frozenset({upstream_port}),
            )
        )
        server = await proxy.start()
        proxy_port = server.sockets[0].getsockname()[1]
        try:
            request = (
                f"GET http://127.0.0.1:{upstream_port}/hello HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{upstream_port}\r\n"
                "Proxy-Authorization: Basic c2VjcmV0\r\n"
                "\r\n"
            ).encode()
            return await _proxy_request(proxy_port, request)
        finally:
            server.close()
            await server.wait_closed()
            upstream.close()
            await upstream.wait_closed()

    response = _run(scenario())
    assert b"200 OK" in response
    assert b"fake-upstream-ok" in response
    # Proxy-Authorization 不能泄给目标服务器
    assert b"c2VjcmV0" not in response


def test_end_to_end_non_allowlisted_target_is_forbidden():
    async def scenario() -> bytes:
        upstream, upstream_port = await _fake_upstream()
        # 只放行别的 IP，127.0.0.1 不在白名单里
        proxy = EgressProxy(
            ProxyConfig(
                allowlist="10.0.0.0/8",
                bind="127.0.0.1",
                port=0,
                allowed_ports=frozenset({upstream_port}),
            )
        )
        server = await proxy.start()
        proxy_port = server.sockets[0].getsockname()[1]
        try:
            request = (
                f"GET http://127.0.0.1:{upstream_port}/hello HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{upstream_port}\r\n\r\n"
            ).encode()
            return await _proxy_request(proxy_port, request)
        finally:
            server.close()
            await server.wait_closed()
            upstream.close()
            await upstream.wait_closed()

    response = _run(scenario())
    assert b"403 Forbidden" in response
    assert b"fake-upstream-ok" not in response


def test_end_to_end_port_not_in_allowed_ports_is_forbidden():
    async def scenario() -> bytes:
        upstream, upstream_port = await _fake_upstream()
        # CIDR 放行 127.0.0.0/8，但端口不在允许列表里
        proxy = EgressProxy(
            ProxyConfig(
                allowlist="127.0.0.0/8",
                bind="127.0.0.1",
                port=0,
                allowed_ports=frozenset({443}),
            )
        )
        server = await proxy.start()
        proxy_port = server.sockets[0].getsockname()[1]
        try:
            request = (
                f"GET http://127.0.0.1:{upstream_port}/hello HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{upstream_port}\r\n\r\n"
            ).encode()
            return await _proxy_request(proxy_port, request)
        finally:
            server.close()
            await server.wait_closed()
            upstream.close()
            await upstream.wait_closed()

    response = _run(scenario())
    assert b"403 Forbidden" in response
    assert b"fake-upstream-ok" not in response


def test_end_to_end_connect_tunnel_is_established():
    """CONNECT 隧道：先回 200 Connection Established，再双向转发。"""

    async def scenario() -> bytes:
        upstream, upstream_port = await _fake_upstream()
        proxy = EgressProxy(
            ProxyConfig(
                allowlist="127.0.0.0/8",
                bind="127.0.0.1",
                port=0,
                allowed_ports=frozenset({upstream_port}),
            )
        )
        server = await proxy.start()
        proxy_port = server.sockets[0].getsockname()[1]
        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", proxy_port)
            try:
                writer.write(
                    f"CONNECT 127.0.0.1:{upstream_port} HTTP/1.1\r\n"
                    f"Host: 127.0.0.1:{upstream_port}\r\n\r\n".encode()
                )
                await writer.drain()
                first = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=5.0)
                rest = await asyncio.wait_for(reader.read(), timeout=5.0)
                return first + rest
            finally:
                writer.close()
                with contextlib.suppress(Exception):
                    await writer.wait_closed()
        finally:
            server.close()
            await server.wait_closed()
            upstream.close()
            await upstream.wait_closed()

    response = _run(scenario())
    assert b"200 Connection Established" in response
    assert b"fake-upstream-ok" in response


def test_end_to_end_connect_to_forbidden_target_is_rejected():
    async def scenario() -> bytes:
        upstream, upstream_port = await _fake_upstream()
        proxy = EgressProxy(
            ProxyConfig(
                allowlist="10.0.0.0/8",
                bind="127.0.0.1",
                port=0,
                allowed_ports=frozenset({upstream_port}),
            )
        )
        server = await proxy.start()
        proxy_port = server.sockets[0].getsockname()[1]
        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", proxy_port)
            try:
                writer.write(
                    f"CONNECT 127.0.0.1:{upstream_port} HTTP/1.1\r\n\r\n".encode()
                )
                await writer.drain()
                return await asyncio.wait_for(reader.read(), timeout=5.0)
            finally:
                writer.close()
                with contextlib.suppress(Exception):
                    await writer.wait_closed()
        finally:
            server.close()
            await server.wait_closed()
            upstream.close()
            await upstream.wait_closed()

    response = _run(scenario())
    assert b"403 Forbidden" in response


def test_proxy_socket_accepts_ipv4_localhost():
    """确认测试环境里 127.0.0.1 可用（环回判定不依赖外网）。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        assert sock.getsockname()[1] > 0

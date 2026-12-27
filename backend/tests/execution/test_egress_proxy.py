"""出口代理测试：白名单判定纯函数 + 本地假上游端到端。

不依赖 Docker、不依赖外网：端到端用例把假上游绑在 127.0.0.1，用一条显式
CIDR 规则（127.0.0.0/8）放行它 —— 既能跑通链路，又符合「环回默认拒绝」
的安全语义。DNS 解析失败用 monkeypatch 模拟，不做真实外网查询。
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import os
import socket

import pytest

from app.services.execution import egress_proxy
from app.services.execution.egress_proxy import (
    EgressProxy,
    ProxyConfig,
    evaluate_target,
    is_allowed,
    is_internal_ip,
    load_config,
    parse_allowed_ports,
    parse_allowlist,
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


def test_malformed_rules_are_dropped():
    rules = parse_allowlist("api.example.com, ,not-a-cidr/999,10.0.0.0/8")
    assert [rule.kind for rule in rules] == ["exact", "cidr"]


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


def test_public_ip_is_not_internal():
    assert is_internal_ip("93.184.216.34") is False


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


def test_cgnat_addresses_count_as_internal():
    """100.64.0.0/10 既不是 private 也不是 reserved，但同样不该被直连。"""
    assert egress_proxy.is_internal_ip("100.64.0.1") is True
    assert egress_proxy.is_internal_ip("93.184.216.34") is False
    # IPv4-mapped IPv6 仍按内嵌地址判定
    assert egress_proxy.is_internal_ip("::ffff:127.0.0.1") is True


def test_failed_resolution_is_rejected():
    rules = parse_allowlist("api.example.com")
    decision = evaluate_target("api.example.com", 443, rules, {443}, [])
    assert decision.allowed is False
    assert decision.reason == "no-resolved-ip"


def test_resolve_target_ip_returns_empty_on_dns_failure(monkeypatch):
    """解析失败返回空列表（用 monkeypatch 模拟，不做真实外网查询）。"""

    def _boom(*args, **kwargs):
        raise socket.gaierror("simulated dns failure")

    monkeypatch.setattr(egress_proxy.socket, "getaddrinfo", _boom)
    assert resolve_target_ip("api.example.com") == []


def test_resolve_target_ip_resolves_ip_literal(monkeypatch):
    """IP 字面量不需要 DNS。"""

    def _boom(*args, **kwargs):
        raise socket.gaierror("simulated dns failure")

    monkeypatch.setattr(egress_proxy.socket, "getaddrinfo", _boom)
    assert resolve_target_ip("127.0.0.1") == ["127.0.0.1"]


# ---------------------------------------------------------------------------
# 端到端：本地假上游 + 代理
# ---------------------------------------------------------------------------


async def _fake_http_upstream() -> tuple[asyncio.AbstractServer, int]:
    """起一个本地假上游 HTTP 服务，返回 ``(server, port)``。

    它会把收到的请求头回显进响应体，便于断言代理做了 origin-form 改写、
    并且没有把 ``Proxy-Authorization`` 泄给上游。
    """

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            request = await reader.readuntil(b"\r\n\r\n")
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            request = b""
        body = b"fake-upstream-ok\n" + request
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


async def _fake_tunnel_upstream() -> tuple[asyncio.AbstractServer, int]:
    """起一个隧道模式的假上游：先发一句问候，之后把收到的字节原样回显。"""

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            writer.write(b"upstream-greeting")
            await writer.drain()
            while True:
                data = await reader.read(4096)
                if not data:
                    break
                writer.write(b"echo:" + data)
                await writer.drain()
        except (ConnectionError, OSError):
            pass
        finally:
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


async def _proxy_request_unix(path: str, raw: bytes, timeout: float = 5.0) -> bytes:
    """通过 Unix socket 向代理发一段原始 HTTP 请求。"""
    reader, writer = await asyncio.open_unix_connection(path)
    try:
        writer.write(raw)
        await writer.drain()
        return await asyncio.wait_for(reader.read(), timeout=timeout)
    finally:
        writer.close()
        with contextlib.suppress(Exception):
            await writer.wait_closed()


async def _socks_connect_ipv4(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    host: str,
    port: int,
) -> bytes:
    """完成 SOCKS5 无认证握手并发送 IPv4 CONNECT，返回 10 字节应答。"""
    writer.write(b"\x05\x01\x00")
    await writer.drain()
    assert await reader.readexactly(2) == b"\x05\x00"
    request = b"\x05\x01\x00\x01" + socket.inet_aton(host) + port.to_bytes(2, "big")
    writer.write(request)
    await writer.drain()
    return await reader.readexactly(10)


async def _socks_connect_ipv4_auth(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    host: str,
    port: int,
    username: str,
    password: str,
) -> bytes:
    """完成 SOCKS5 用户名/密码认证并发送 IPv4 CONNECT。"""
    writer.write(b"\x05\x02\x00\x02")
    await writer.drain()
    assert await reader.readexactly(2) == b"\x05\x02"
    raw_user = username.encode("utf-8")
    raw_password = password.encode("utf-8")
    writer.write(b"\x01" + bytes((len(raw_user),)) + raw_user + bytes((len(raw_password),)) + raw_password)
    await writer.drain()
    assert await reader.readexactly(2) == b"\x01\x00"
    request = b"\x05\x01\x00\x01" + socket.inet_aton(host) + port.to_bytes(2, "big")
    writer.write(request)
    await writer.drain()
    return await reader.readexactly(10)


def _run(coro) -> bytes:
    return asyncio.run(coro)


def _proxy_config(allowlist: str, upstream_port: int, allowed_ports=None) -> ProxyConfig:
    """构造只监听本地回环的代理配置。"""
    if allowed_ports is None:
        allowed_ports = frozenset({upstream_port})
    return ProxyConfig(
        allowlist=allowlist,
        bind="127.0.0.1",
        port=0,
        allowed_ports=frozenset(allowed_ports),
    )


def test_end_to_end_allowlisted_target_is_forwarded():
    async def scenario() -> bytes:
        upstream, upstream_port = await _fake_http_upstream()
        proxy = EgressProxy(_proxy_config("127.0.0.0/8", upstream_port))
        server = await proxy.start()
        assert isinstance(server, asyncio.Server)
        assert server.sockets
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
    # 请求被改写成 origin-form
    assert b"GET /hello HTTP/1.1" in response
    # Proxy-Authorization 不能泄给目标服务器
    assert b"proxy-authorization" not in response.lower()
    assert b"c2VjcmV0" not in response


def test_end_to_end_non_allowlisted_target_is_forbidden():
    async def scenario() -> bytes:
        upstream, upstream_port = await _fake_http_upstream()
        # 只放行别的网段，127.0.0.1 不在白名单里
        proxy = EgressProxy(_proxy_config("10.0.0.0/8", upstream_port))
        server = await proxy.start()
        assert isinstance(server, asyncio.Server)
        assert server.sockets
        proxy_port = server.sockets[0].getsockname()[1]
        try:
            request = (
                f"GET http://127.0.0.1:{upstream_port}/hello HTTP/1.1\r\nHost: 127.0.0.1:{upstream_port}\r\n\r\n"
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
        upstream, upstream_port = await _fake_http_upstream()
        # CIDR 放行 127.0.0.0/8，但端口不在允许列表里
        proxy = EgressProxy(_proxy_config("127.0.0.0/8", upstream_port, allowed_ports={443}))
        server = await proxy.start()
        assert isinstance(server, asyncio.Server)
        assert server.sockets
        proxy_port = server.sockets[0].getsockname()[1]
        try:
            request = (
                f"GET http://127.0.0.1:{upstream_port}/hello HTTP/1.1\r\nHost: 127.0.0.1:{upstream_port}\r\n\r\n"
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
    """CONNECT 隧道：先回 200 Connection Established，再双向转发裸字节。"""

    async def scenario() -> bytes:
        upstream, upstream_port = await _fake_tunnel_upstream()
        proxy = EgressProxy(_proxy_config("127.0.0.0/8", upstream_port))
        server = await proxy.start()
        assert isinstance(server, asyncio.Server)
        assert server.sockets
        proxy_port = server.sockets[0].getsockname()[1]
        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", proxy_port)
            try:
                writer.write(
                    f"CONNECT 127.0.0.1:{upstream_port} HTTP/1.1\r\n"
                    f"Host: 127.0.0.1:{upstream_port}\r\n\r\n".encode()
                )
                await writer.drain()
                established = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=5.0)
                # 隧道建立后发裸字节，验证双向转发
                writer.write(b"ping")
                await writer.drain()
                echoed = await asyncio.wait_for(reader.readuntil(b"echo:ping"), timeout=5.0)
                return established + echoed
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
    assert b"upstream-greeting" in response
    assert b"echo:ping" in response


def test_end_to_end_connect_to_forbidden_target_is_rejected():
    async def scenario() -> bytes:
        upstream, upstream_port = await _fake_tunnel_upstream()
        proxy = EgressProxy(_proxy_config("10.0.0.0/8", upstream_port))
        server = await proxy.start()
        assert isinstance(server, asyncio.Server)
        assert server.sockets
        proxy_port = server.sockets[0].getsockname()[1]
        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", proxy_port)
            try:
                writer.write(f"CONNECT 127.0.0.1:{upstream_port} HTTP/1.1\r\n\r\n".encode())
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


def test_end_to_end_loopback_is_rejected_without_explicit_cidr_rule():
    """没有显式 CIDR 放行时，回环地址必须拒绝（安全语义）。"""

    async def scenario() -> bytes:
        upstream, upstream_port = await _fake_http_upstream()
        # 只放行主机名规则，不含 127.0.0.0/8
        proxy = EgressProxy(_proxy_config("localhost", upstream_port))
        server = await proxy.start()
        assert isinstance(server, asyncio.Server)
        assert server.sockets
        proxy_port = server.sockets[0].getsockname()[1]
        try:
            request = (
                f"GET http://127.0.0.1:{upstream_port}/hello HTTP/1.1\r\nHost: 127.0.0.1:{upstream_port}\r\n\r\n"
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


def test_proxy_socket_accepts_ipv4_localhost():
    """确认测试环境里 127.0.0.1 可用（环回判定不依赖外网）。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        assert sock.getsockname()[1] > 0


def test_load_config_reads_unix_socket_path():
    config = load_config({egress_proxy.ENV_SOCKET: "  /run/prism/egress.sock  "})
    assert config.unix_socket == "/run/prism/egress.sock"


@pytest.mark.skipif(os.name == "nt" or not hasattr(socket, "AF_UNIX"), reason="Unix socket 监听只在 POSIX 上验证")
def test_unix_socket_listener_forwards_allowlisted_target(tmp_path):
    async def scenario() -> bytes:
        upstream, upstream_port = await _fake_http_upstream()
        socket_path = tmp_path / "egress.sock"
        proxy = EgressProxy(
            ProxyConfig(
                allowlist="127.0.0.0/8",
                bind="127.0.0.1",
                port=0,
                unix_socket=str(socket_path),
                allowed_ports=frozenset({upstream_port}),
            )
        )
        server = await proxy.start_unix()
        try:
            request = (
                f"GET http://127.0.0.1:{upstream_port}/hello HTTP/1.1\r\nHost: 127.0.0.1:{upstream_port}\r\n\r\n"
            ).encode()
            return await _proxy_request_unix(str(socket_path), request)
        finally:
            await proxy.close(server)
            upstream.close()
            await upstream.wait_closed()

    response = _run(scenario())
    assert b"200 OK" in response
    assert b"fake-upstream-ok" in response


@pytest.mark.skipif(
    os.name == "nt" or not hasattr(socket, "AF_UNIX"),
    reason="Unix socket 路径检查只在 POSIX 上验证",
)
def test_unix_socket_path_rejects_regular_file(tmp_path):
    path = tmp_path / "not-a-socket"
    path.write_text("plain-file", encoding="utf8")

    async def scenario() -> None:
        proxy = EgressProxy(ProxyConfig(bind="127.0.0.1", port=0, unix_socket=str(path)))
        with pytest.raises(OSError):
            await proxy.start_unix()

    asyncio.run(scenario())


def test_socks5_connect_forwards_allowlisted_target():
    async def scenario() -> None:
        upstream, upstream_port = await _fake_tunnel_upstream()
        proxy = EgressProxy(_proxy_config("127.0.0.0/8", upstream_port))
        server = await proxy.start()
        assert isinstance(server, asyncio.Server)
        proxy_port = server.sockets[0].getsockname()[1]
        reader, writer = await asyncio.open_connection("127.0.0.1", proxy_port)
        try:
            reply = await _socks_connect_ipv4(reader, writer, "127.0.0.1", upstream_port)
            assert reply[:2] == b"\x05\x00"
            greeting = await reader.readexactly(len(b"upstream-greeting"))
            assert greeting == b"upstream-greeting"
            writer.write(b"ping")
            await writer.drain()
            echoed = await reader.readexactly(len(b"echo:ping"))
            assert echoed == b"echo:ping"
        finally:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()
            server.close()
            await server.wait_closed()
            upstream.close()
            await upstream.wait_closed()

    asyncio.run(scenario())


def test_socks5_denies_non_allowlisted_target():
    async def scenario() -> None:
        proxy = EgressProxy(_proxy_config("10.0.0.0/8", 443))
        server = await proxy.start()
        assert isinstance(server, asyncio.Server)
        proxy_port = server.sockets[0].getsockname()[1]
        reader, writer = await asyncio.open_connection("127.0.0.1", proxy_port)
        try:
            reply = await _socks_connect_ipv4(reader, writer, "127.0.0.1", 443)
            assert reply[:2] == b"\x05\x02"
        finally:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()
            server.close()
            await server.wait_closed()

    asyncio.run(scenario())


def test_socks5_rejects_missing_no_auth_method():
    async def scenario() -> None:
        proxy = EgressProxy(_proxy_config("127.0.0.0/8", 443))
        server = await proxy.start()
        assert isinstance(server, asyncio.Server)
        proxy_port = server.sockets[0].getsockname()[1]
        reader, writer = await asyncio.open_connection("127.0.0.1", proxy_port)
        try:
            writer.write(b"\x05\x01\x02")
            await writer.drain()
            assert await reader.readexactly(2) == b"\x05\xff"
        finally:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()
            server.close()
            await server.wait_closed()

    asyncio.run(scenario())


@pytest.mark.skipif(
    os.name == "nt" or not hasattr(socket, "AF_UNIX"),
    reason="Unix socket SOCKS5 只在 POSIX 上验证",
)
def test_unix_socket_accepts_socks5(tmp_path):
    async def scenario() -> None:
        upstream, upstream_port = await _fake_tunnel_upstream()
        socket_path = tmp_path / "egress.sock"
        proxy = EgressProxy(
            ProxyConfig(
                allowlist="127.0.0.0/8",
                bind="127.0.0.1",
                port=0,
                unix_socket=str(socket_path),
                allowed_ports=frozenset({upstream_port}),
            )
        )
        server = await proxy.start_unix()
        reader, writer = await asyncio.open_unix_connection(str(socket_path))
        try:
            reply = await _socks_connect_ipv4(reader, writer, "127.0.0.1", upstream_port)
            assert reply[:2] == b"\x05\x00"
            greeting = await reader.readexactly(len(b"upstream-greeting"))
            assert greeting == b"upstream-greeting"
        finally:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()
            await proxy.close(server)
            upstream.close()
            await upstream.wait_closed()

    asyncio.run(scenario())


def _basic_auth(username: str, password: str) -> str:
    token = base64.b64encode(f"{username}:{password}".encode()).decode("ascii")
    return f"Basic {token}"


def test_http_proxy_requires_configured_token():
    async def scenario() -> tuple[bytes, bytes]:
        upstream, upstream_port = await _fake_http_upstream()
        proxy = EgressProxy(
            ProxyConfig(
                allowlist="127.0.0.0/8",
                bind="127.0.0.1",
                port=0,
                allowed_ports=frozenset({upstream_port}),
                auth_token="secret",
            )
        )
        server = await proxy.start()
        assert isinstance(server, asyncio.Server)
        proxy_port = server.sockets[0].getsockname()[1]
        request = (
            f"GET http://127.0.0.1:{upstream_port}/hello HTTP/1.1\r\nHost: 127.0.0.1:{upstream_port}\r\n\r\n"
        ).encode()
        try:
            denied = await _proxy_request(proxy_port, request)
            accepted = await _proxy_request(
                proxy_port,
                request.replace(
                    b"\r\n\r\n",
                    f"\r\nProxy-Authorization: {_basic_auth('job-1', 'secret')}\r\n\r\n".encode(),
                ),
            )
            return denied, accepted
        finally:
            server.close()
            await server.wait_closed()
            upstream.close()
            await upstream.wait_closed()

    denied, accepted = _run(scenario())
    assert b"407 Proxy Authentication Required" in denied
    assert b"Proxy-Authenticate: Basic" in denied
    assert b"200 OK" in accepted
    assert b"fake-upstream-ok" in accepted


def test_socks5_requires_username_password_when_token_is_configured():
    async def scenario() -> None:
        upstream, upstream_port = await _fake_tunnel_upstream()
        proxy = EgressProxy(
            ProxyConfig(
                allowlist="127.0.0.0/8",
                bind="127.0.0.1",
                port=0,
                allowed_ports=frozenset({upstream_port}),
                auth_token="secret",
            )
        )
        server = await proxy.start()
        assert isinstance(server, asyncio.Server)
        proxy_port = server.sockets[0].getsockname()[1]
        reader, writer = await asyncio.open_connection("127.0.0.1", proxy_port)
        try:
            writer.write(b"\x05\x01\x00")
            await writer.drain()
            assert await reader.readexactly(2) == b"\x05\xff"
            writer.close()
            await writer.wait_closed()

            reader, writer = await asyncio.open_connection("127.0.0.1", proxy_port)
            reply = await _socks_connect_ipv4_auth(reader, writer, "127.0.0.1", upstream_port, "job-1", "secret")
            assert reply[:2] == b"\x05\x00"
            greeting = await reader.readexactly(len(b"upstream-greeting"))
            assert greeting == b"upstream-greeting"
        finally:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()
            server.close()
            await server.wait_closed()
            upstream.close()
            await upstream.wait_closed()

    asyncio.run(scenario())


def test_socks5_rejects_wrong_password_when_token_is_configured():
    async def scenario() -> None:
        proxy = EgressProxy(
            ProxyConfig(
                allowlist="127.0.0.0/8",
                bind="127.0.0.1",
                port=0,
                auth_token="secret",
            )
        )
        server = await proxy.start()
        assert isinstance(server, asyncio.Server)
        proxy_port = server.sockets[0].getsockname()[1]
        reader, writer = await asyncio.open_connection("127.0.0.1", proxy_port)
        try:
            writer.write(b"\x05\x01\x02")
            await writer.drain()
            assert await reader.readexactly(2) == b"\x05\x02"
            writer.write(b"\x01\x03job\x05wrong")
            await writer.drain()
            assert await reader.readexactly(2) == b"\x01\x01"
        finally:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()
            server.close()
            await server.wait_closed()

    asyncio.run(scenario())


def test_load_config_reads_auth_token():
    config = load_config(
        {
            egress_proxy.ENV_TOKEN: "  secret  ",
            egress_proxy.ENV_EVENT_LOG: " /tmp/egress-events.jsonl ",
            egress_proxy.ENV_RULES_DIR: " /tmp/egress-rules ",
        }
    )
    assert config.auth_token == "secret"
    assert config.event_log == "/tmp/egress-events.jsonl"
    assert config.rules_dir == "/tmp/egress-rules"


def test_per_job_rules_override_global_and_missing_rules_deny(tmp_path):
    async def scenario() -> tuple[bytes, bytes]:
        upstream, upstream_port = await _fake_http_upstream()
        (tmp_path / "job-1.rules").write_text("127.0.0.0/8", encoding="utf-8")
        proxy = EgressProxy(
            ProxyConfig(
                allowlist="example.com",
                bind="127.0.0.1",
                port=0,
                allowed_ports=frozenset({upstream_port}),
                auth_token="secret",
                rules_dir=str(tmp_path),
            )
        )
        server = await proxy.start()
        assert isinstance(server, asyncio.Server)
        proxy_port = server.sockets[0].getsockname()[1]
        request = (
            f"GET http://127.0.0.1:{upstream_port}/hello HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{upstream_port}\r\n"
            f"Proxy-Authorization: {_basic_auth('job-1', 'secret')}\r\n\r\n"
        ).encode()
        missing = request.replace(
            _basic_auth("job-1", "secret").encode(),
            _basic_auth("job-2", "secret").encode(),
        )
        try:
            allowed = await _proxy_request(proxy_port, request)
            denied = await _proxy_request(proxy_port, missing)
            return allowed, denied
        finally:
            server.close()
            await server.wait_closed()
            upstream.close()
            await upstream.wait_closed()

    allowed, denied = _run(scenario())
    assert b"200 OK" in allowed
    assert b"fake-upstream-ok" in allowed
    assert b"403 Forbidden" in denied


def test_violation_event_log_records_denied_http_target(tmp_path):
    event_log = tmp_path / "egress-events.jsonl"

    async def scenario() -> bytes:
        proxy = EgressProxy(
            ProxyConfig(
                allowlist="127.0.0.0/8",
                bind="127.0.0.1",
                port=0,
                allowed_ports=frozenset({80}),
                auth_token="secret",
                event_log=str(event_log),
            )
        )
        server = await proxy.start()
        assert isinstance(server, asyncio.Server)
        proxy_port = server.sockets[0].getsockname()[1]
        request = (
            "GET http://192.0.2.1/hello HTTP/1.1\r\n"
            "Host: 192.0.2.1\r\n"
            f"Proxy-Authorization: {_basic_auth('job-1', 'secret')}\r\n\r\n"
        ).encode()
        try:
            return await _proxy_request(proxy_port, request)
        finally:
            server.close()
            await server.wait_closed()

    response = _run(scenario())
    assert b"403 Forbidden" in response
    events = [json.loads(line) for line in event_log.read_text().splitlines()]
    assert len(events) == 1
    event = events[0]
    assert event["type"] == "egress_denied"
    assert event["protocol"] == "http"
    assert event["method"] == "GET"
    assert event["user"] == "job-1"
    assert event["host"] == "192.0.2.1"
    assert event["port"] == 80
    assert event["reason"]
    assert event["time"]


def test_violation_event_log_records_denied_socks_target(tmp_path):
    event_log = tmp_path / "egress-events.jsonl"

    async def scenario() -> bytes:
        proxy = EgressProxy(
            ProxyConfig(
                allowlist="127.0.0.0/8",
                bind="127.0.0.1",
                port=0,
                allowed_ports=frozenset({80}),
                auth_token="secret",
                event_log=str(event_log),
            )
        )
        server = await proxy.start()
        assert isinstance(server, asyncio.Server)
        proxy_port = server.sockets[0].getsockname()[1]
        reader, writer = await asyncio.open_connection("127.0.0.1", proxy_port)
        try:
            return await _socks_connect_ipv4_auth(reader, writer, "192.0.2.1", 80, "job-2", "secret")
        finally:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()
            server.close()
            await server.wait_closed()

    reply = _run(scenario())
    assert reply[:2] == b"\x05\x02"
    events = [json.loads(line) for line in event_log.read_text().splitlines()]
    assert len(events) == 1
    event = events[0]
    assert event["protocol"] == "socks5"
    assert event["method"] == "CONNECT"
    assert event["user"] == "job-2"
    assert event["host"] == "192.0.2.1"
    assert event["port"] == 80

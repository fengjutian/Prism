"""执行器出口代理：只放行白名单目标的 HTTP 正向代理。

问题 → 根因 → 方案 → 边界

- **问题**：隔离执行器容器当前用 ``docker run --network none`` 完全断网。V0.3 要补
  「允许容器访问指定白名单主机，其余一律拒绝」的网络白名单能力。
- **根因**：Docker 本身没有按域名放行的能力。容器所在网络只要还有一条直达外网的
  路由，容器就能绕过任何基于域名的限制。要做到「只有白名单主机可达」，唯一可靠
  的路径是：容器网络没有外网直达路由，所有出网都必须经过一个按白名单放行的出口
  代理，由代理决定放行与否。
- **方案**：本模块是一个纯标准库（asyncio）实现的 HTTP/SOCKS5 正向代理，HTTP
  同时支持 ``CONNECT`` 隧道与 absolute-URI 形式的普通 HTTP，另支持 SOCKS5
  CONNECT。默认无认证；配置 ``EXECUTOR_EGRESS_TOKEN`` 后要求 HTTP Basic 或
  SOCKS5 用户名/密码认证（用户名可用于日志归属，密码是共享 token）。代理监听
  在宿主机（或独立容器）上，执行器容器通过
  ``HTTP_PROXY`` / ``HTTPS_PROXY`` / ``ALL_PROXY`` 指向它。配置
  ``EXECUTOR_EGRESS_SOCKET`` 时额外监听一个 Unix socket，供 bwrap/OCI 等没有
  Docker 共享网络的轻量后端在沙箱内转发；TCP 监听保持不变。同一个端口/socket
  根据首字节自动区分 HTTP 与 SOCKS5。
  代理自己解析目标域名得到 IP，校验 IP 段与端口白名单后，**直接连接已解析的 IP**
  （不再二次解析，防 DNS rebinding），只放行命中的目标。
- **边界**：
  - 支持 HTTP/HTTPS（CONNECT）与 SOCKS5，不解密 TLS、不做内容过滤；
  - 可选 token 认证；Unix socket 与 TCP 复用同一套认证和协议处理；
  - 可选 ``EXECUTOR_EGRESS_EVENT_LOG`` 把策略拒绝写成 JSONL，供审计，不改变请求结果；
  - 判定逻辑（纯函数）与网络 IO 分离，白名单语义可独立单测；
  - 未配置 token 时不做认证，部署时必须只监听在执行器容器可达的网段；
  - 判定基于「代理自己解析出的 IP + 规则」，不依赖容器的 DNS 配置；
  - 白名单里的私网/环回/链路本地地址必须用显式 CIDR 规则放行，否则一律拒绝
    （云厂商元数据服务 ``169.254.169.254`` 属于链路本地，默认拒绝）。

模块可作为进程运行::

    python -m app.services.execution.egress_proxy

只依赖标准库，可独立于后端其余部分启动。
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hmac
import ipaddress
import json
import logging
import os
import signal
import socket
import stat
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

logger = logging.getLogger("app.services.execution.egress_proxy")

# --- 环境变量名 -------------------------------------------------------------
ENV_ALLOWLIST = "EXECUTOR_EGRESS_ALLOWLIST"
ENV_BIND = "EXECUTOR_EGRESS_BIND"
ENV_PORT = "EXECUTOR_EGRESS_PORT"
ENV_SOCKET = "EXECUTOR_EGRESS_SOCKET"
ENV_ALLOWED_PORTS = "EXECUTOR_EGRESS_ALLOWED_PORTS"
ENV_CONNECT_TIMEOUT = "EXECUTOR_EGRESS_CONNECT_TIMEOUT"
ENV_LOG_LEVEL = "EXECUTOR_EGRESS_LOG_LEVEL"
ENV_TOKEN = "EXECUTOR_EGRESS_TOKEN"
ENV_EVENT_LOG = "EXECUTOR_EGRESS_EVENT_LOG"
ENV_RULES_DIR = "EXECUTOR_EGRESS_RULES_DIR"

# --- 默认值 -----------------------------------------------------------------
DEFAULT_ALLOWLIST = ""
DEFAULT_BIND = "0.0.0.0"
DEFAULT_PORT = 3128
DEFAULT_ALLOWED_PORTS = "80,443"
DEFAULT_CONNECT_TIMEOUT = 10.0
DEFAULT_LOG_LEVEL = "INFO"

#: 请求头最大字节数，超出直接判 400。
MAX_HEAD_BYTES = 64 * 1024
#: 转发普通 HTTP 时要剔除的 hop-by-hop 头（不含 Transfer-Encoding/Content-Length，
#: 那两个是端到端的消息体框架头，剔掉会让上游解析错消息体）。
HOP_BY_HOP_HEADERS = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "proxy-connection",
        "te",
        "trailer",
        "upgrade",
    }
)

RuleKind = Literal["exact", "suffix", "cidr"]


@dataclass(frozen=True)
class AllowRule:
    """一条白名单规则。

    - ``kind="exact"``：精确主机名，只匹配该主机本身，不匹配其子域；
    - ``kind="suffix"``：以 ``.`` 开头的后缀规则，匹配子域，不匹配裸域；
    - ``kind="cidr"``：CIDR，匹配目标**解析后**的 IP。
    - ``port``：显式端口（写在主机名规则后面）。为 ``None`` 时表示该规则适用
      ``EXECUTOR_EGRESS_ALLOWED_PORTS`` 里的端口。
    """

    kind: RuleKind
    host: str = ""
    port: int | None = None
    network: ipaddress.IPv4Network | ipaddress.IPv6Network | None = None


@dataclass(frozen=True)
class ProxyConfig:
    """出口代理的运行配置。"""

    allowlist: str = DEFAULT_ALLOWLIST
    bind: str = DEFAULT_BIND
    port: int = DEFAULT_PORT
    unix_socket: str = ""
    allowed_ports: frozenset[int] = frozenset({80, 443})
    connect_timeout: float = DEFAULT_CONNECT_TIMEOUT
    log_level: str = DEFAULT_LOG_LEVEL
    auth_token: str = ""
    event_log: str = ""
    rules_dir: str = ""


@dataclass(frozen=True)
class Decision:
    """一次目标判定的结果。

    ``allowed`` 是否放行；``reason`` 是给日志看的短原因；``target_ips`` 是
    **已解析且已授权**的 IP 列表，代理只会连接这些 IP（防 DNS rebinding）。
    """

    allowed: bool
    reason: str
    target_ips: tuple[str, ...] = field(default_factory=tuple)


# ---------------------------------------------------------------------------
# 解析
# ---------------------------------------------------------------------------


def parse_allowlist(raw: str | None) -> list[AllowRule]:
    """把逗号分隔的白名单字符串解析成规则列表。

    非法条目会被丢弃并记一条 warning，不影响其它条目。
    """
    rules: list[AllowRule] = []
    for chunk in (raw or "").split(","):
        entry = chunk.strip()
        if not entry:
            continue
        rule = _parse_rule(entry)
        if rule is None:
            logger.warning("白名单条目无法解析，已忽略: %s", entry)
            continue
        rules.append(rule)
    return rules


def parse_allowed_ports(raw: str | None) -> frozenset[int]:
    """解析 ``EXECUTOR_EGRESS_ALLOWED_PORTS``，非法端口忽略。"""
    ports: set[int] = set()
    for chunk in (raw or "").split(","):
        entry = chunk.strip()
        if not entry:
            continue
        if not entry.isdigit():
            logger.warning("端口不是合法数字，已忽略: %s", entry)
            continue
        port = int(entry)
        if not 1 <= port <= 65535:
            logger.warning("端口超出范围，已忽略: %s", entry)
            continue
        ports.add(port)
    return frozenset(ports)


def _parse_rule(entry: str) -> AllowRule | None:
    """解析单条规则；无法解析返回 ``None``。"""
    if "/" in entry:
        return _parse_cidr_rule(entry)
    return _parse_host_rule(entry)


def _parse_cidr_rule(entry: str) -> AllowRule | None:
    """解析 CIDR 规则。

    冻结契约里「端口」只跟在主机名规则后面，因此这里不解析 ``10.0.0.0/8:8080``：
    CIDR 规则的端口一律由 ``EXECUTOR_EGRESS_ALLOWED_PORTS`` 决定。
    """
    try:
        network = ipaddress.ip_network(entry, strict=False)
    except ValueError:
        return None
    return AllowRule(kind="cidr", network=network)


def _parse_host_rule(entry: str) -> AllowRule | None:
    """解析主机名规则（精确 / 后缀），可选带 ``:port``。"""
    text = entry.strip()
    port: int | None = None
    if text.startswith("["):
        end = text.find("]")
        if end < 0:
            return None
        host = text[1:end]
        rest = text[end + 1 :]
        if rest.startswith(":"):
            if not rest[1:].isdigit():
                return None
            port = int(rest[1:])
        elif rest:
            return None
    elif text.count(":") == 1:
        head, _, tail = text.partition(":")
        if not tail.isdigit():
            return None
        host = head
        port = int(tail)
    else:
        host = text
    if port is not None and not 1 <= port <= 65535:
        return None
    normalized = _normalize_host(host)
    if not normalized:
        return None
    kind: RuleKind = "suffix" if normalized.startswith(".") else "exact"
    return AllowRule(kind=kind, host=normalized, port=port)


def _normalize_host(host: str) -> str:
    """规范化主机名：去空白、去方括号、转小写、去尾部根点。"""
    value = (host or "").strip().lower()
    if value.startswith("[") and value.endswith("]"):
        value = value[1:-1]
    return value.rstrip(".")


# ---------------------------------------------------------------------------
# 判定（纯函数）
# ---------------------------------------------------------------------------


def is_internal_ip(ip: str) -> bool:
    """判断 IP 是否属于私有 / 环回 / 链路本地 / 组播 / 保留段。

    IPv4-mapped IPv6（``::ffff:127.0.0.1``）按其内嵌的 IPv4 判定。
    无法解析的字符串按内部地址处理（拒绝）。
    """
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return True
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        return is_internal_ip(str(addr.ipv4_mapped))
    # `not is_global` 比逐个列 is_private/is_reserved 更严：100.64.0.0/10
    # （CGNAT / 部分云的内网段）既不是 private 也不是 reserved，但同样不可达。
    return not addr.is_global


def resolve_target_ip(host: str) -> list[str]:
    """解析主机名，返回去重后的 IP 列表（IPv4 优先）。

    解析失败返回空列表（调用方据此拒绝）。IP 字面量直接原样返回，不经过
    系统解析器。
    """
    name = _normalize_host(host)
    if not name:
        return []
    if _is_ip_literal(name):
        return [name]
    try:
        infos = socket.getaddrinfo(name, None, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError, OSError):
        return []
    found: list[str] = []
    for info in infos:
        addr = info[4][0]
        if addr not in found:
            found.append(addr)
    return sorted(found, key=lambda ip: (":" in ip, ip))


def _ip_in_network(ip: str, network: ipaddress.IPv4Network | ipaddress.IPv6Network) -> bool:
    """判断 IP 是否落在网段内（IPv4-mapped IPv6 按内嵌 IPv4 判定）。"""
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if addr.version == network.version:
        return addr in network
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        return addr.ipv4_mapped.version == network.version and addr.ipv4_mapped in network
    return False


def _rule_host_matches(rule: AllowRule, host: str) -> bool:
    """规则是否匹配目标主机名（精确 / 后缀）。"""
    if rule.kind == "exact":
        return host == rule.host
    if rule.kind == "suffix":
        # 后缀规则要求以 ".base" 结尾，因此裸域 example.com 不会命中 .example.com
        return host.endswith(rule.host) and len(host) > len(rule.host)
    return False


def _rule_port_ok(rule: AllowRule, port: int, allowed_ports: Iterable[int]) -> bool:
    """规则是否允许该端口：显式端口要求相等，否则要求落在 allowed_ports 里。"""
    if rule.port is not None:
        return port == rule.port
    return port in allowed_ports


def _coerce_rules(rules: Sequence[AllowRule] | Sequence[str] | str) -> list[AllowRule]:
    """把规则参数统一成 ``AllowRule`` 列表。

    允许直接传原始白名单字符串（单条或逗号分隔），方便调用方少写一步解析。
    """
    if isinstance(rules, str):
        return parse_allowlist(rules)
    result: list[AllowRule] = []
    for item in rules:
        if isinstance(item, AllowRule):
            result.append(item)
        else:
            result.extend(parse_allowlist(str(item)))
    return result


def _coerce_ports(allowed_ports: Iterable[int] | str) -> frozenset[int]:
    """把端口参数统一成 ``frozenset[int]``。"""
    if isinstance(allowed_ports, str):
        return parse_allowed_ports(allowed_ports)
    return frozenset(int(port) for port in allowed_ports)


def evaluate_target(
    host: str,
    port: int,
    rules: Sequence[AllowRule] | Sequence[str] | str,
    allowed_ports: Iterable[int] | str,
    resolved_ips: Sequence[str] | None = None,
) -> Decision:
    """判定一个目标是否放行，并返回**已授权**的目标 IP 列表。

    判定顺序：

    1. 规范化主机名；
    2. 逐个检查解析出的 IP：落在私有 / 环回 / 链路本地 / 组播 / 保留段的 IP
       默认不可用，只有被某条**端口也匹配**的 CIDR 规则显式覆盖时才可用；
       一个可用 IP 都没有则拒绝（fail closed）；
    3. 主机名规则（精确 / 后缀）与 CIDR 规则逐条匹配，端口也要匹配；
       主机名规则只授权解析到的公网 IP，CIDR 规则只授权网段内的 IP；
    4. 命中即放行，返回可用于连接的 IP 列表（代理只连这些 IP，不做二次解析）。

    ``resolved_ips`` 为 ``None`` 表示调用方没有 IP 信息，此时只按主机名语义
    判定；显式传空列表表示解析失败，直接拒绝。
    """
    normalized = _normalize_host(host)
    if not normalized:
        return Decision(False, "invalid-host")

    parsed_rules = _coerce_rules(rules)
    ports = _coerce_ports(allowed_ports)

    ips = ([normalized] if _is_ip_literal(normalized) else []) if resolved_ips is None else list(resolved_ips)
    if resolved_ips is not None and not ips:
        # 调用方明确给了「解析结果为空」→ 解析失败，拒绝
        return Decision(False, "no-resolved-ip")

    cidr_rules = [rule for rule in parsed_rules if rule.kind == "cidr" and rule.network is not None]
    permitted: list[str] = []
    public_ips: list[str] = []
    for ip in ips:
        if not is_internal_ip(ip):
            permitted.append(ip)
            public_ips.append(ip)
            continue
        # 内部 IP 只有被「端口也匹配」的 CIDR 规则显式覆盖时才可用。
        # `cidr_rules` 建表时已经滤掉 network 为空的规则，这里再判一次是让收窄对
        # 类型检查可见——顺带把「空网络」挡在比较之外，不给它一次意外放行的机会。
        if any(
            rule.network is not None and _ip_in_network(ip, rule.network) and _rule_port_ok(rule, port, ports)
            for rule in cidr_rules
        ):
            permitted.append(ip)
    if ips and not permitted:
        return Decision(False, "internal-address")

    authorized = False
    targets: list[str] = []
    for rule in parsed_rules:
        if rule.kind == "cidr":
            if rule.network is None:
                continue
            if not _rule_port_ok(rule, port, ports):
                continue
            matched = [ip for ip in permitted if _ip_in_network(ip, rule.network)]
            if not matched:
                continue
            authorized = True
            targets.extend(matched)
            continue
        if not _rule_host_matches(rule, normalized):
            continue
        if not _rule_port_ok(rule, port, ports):
            continue
        authorized = True
        # 主机名规则只授权解析到的公网 IP：DNS 把域名指到内网时不能借主机名规则放行
        targets.extend(public_ips)

    if not authorized:
        return Decision(False, "not-allowed")
    unique: list[str] = []
    for ip in targets:
        if ip not in unique:
            unique.append(ip)
    return Decision(True, "allowed", tuple(unique))


def is_allowed(
    host: str,
    port: int,
    rules: Sequence[AllowRule] | Sequence[str] | str,
    allowed_ports: Iterable[int] | str,
    resolved_ips: Sequence[str] | None = None,
) -> bool:
    """判定目标是否放行（``evaluate_target`` 的布尔封装，便于单测）。

    ``rules`` 可以是 :class:`AllowRule` 列表，也可以直接是白名单字符串；
    ``allowed_ports`` 可以是端口集合，也可以是 ``"80,443"`` 这样的字符串。
    """
    return evaluate_target(host, port, rules, allowed_ports, resolved_ips).allowed


def _is_ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


# ---------------------------------------------------------------------------
# HTTP 报文解析
# ---------------------------------------------------------------------------


async def _read_head(reader: asyncio.StreamReader, prefix: bytes = b"") -> tuple[bytes, bytes]:
    """读取请求头，返回 ``(头部字节, 剩余字节)``。

    头部以 ``\\r\\n\\r\\n`` 结束；超过 ``MAX_HEAD_BYTES`` 抛 ``ValueError``。
    ``prefix`` 是协议探测时已经读出的首字节。
    """
    buf = bytearray(prefix)
    while True:
        chunk = await reader.read(4096)
        if not chunk:
            if buf:
                raise ValueError("请求头不完整")
            return b"", b""
        buf.extend(chunk)
        index = buf.find(b"\r\n\r\n")
        if index >= 0:
            return bytes(buf[: index + 4]), bytes(buf[index + 4 :])
        if len(buf) > MAX_HEAD_BYTES:
            raise ValueError("请求头过大")


def parse_head(head: bytes) -> tuple[str, str, str, list[tuple[str, str]]]:
    """解析请求头，返回 ``(方法, 目标, 版本, [(头名, 头值)])``。"""
    lines = head.decode("latin-1").split("\r\n")
    parts = lines[0].split(" ")
    if len(parts) != 3:
        raise ValueError("请求行格式非法")
    method, target, version = parts
    headers: list[tuple[str, str]] = []
    for line in lines[1:]:
        if not line:
            continue
        name, sep, value = line.partition(":")
        if not sep:
            continue
        headers.append((name.strip(), value.strip()))
    return method, target, version, headers


def _split_authority(authority: str, default_port: int | None) -> tuple[str, int]:
    """拆分 ``host[:port]``（支持 ``[ipv6]:port``），去掉 userinfo。

    ``default_port`` 为 ``None`` 表示端口必须显式给出。
    """
    text = authority.strip()
    if "@" in text:
        text = text.rsplit("@", 1)[1]
    host = text
    port = default_port
    if host.startswith("["):
        end = host.find("]")
        if end < 0:
            raise ValueError("IPv6 主机格式非法")
        name = host[1:end]
        rest = host[end + 1 :]
        if rest.startswith(":"):
            if not rest[1:].isdigit():
                raise ValueError("端口非法")
            port = int(rest[1:])
        elif rest:
            raise ValueError("authority 格式非法")
        host = name
    elif host.count(":") == 1:
        name, _, tail = host.partition(":")
        if not tail.isdigit():
            raise ValueError("端口非法")
        host = name
        port = int(tail)
    if port is None:
        raise ValueError("缺少端口")
    return host, port


def _host_header(host: str, port: int) -> str:
    if port == 80:
        return host
    if ":" in host:
        return f"[{host}]:{port}"
    return f"{host}:{port}"


def _hop_by_hop_names(headers: Sequence[tuple[str, str]]) -> set[str]:
    """收集要剔除的 hop-by-hop 头名。

    除了固定的 hop-by-hop 集合，还包含 ``Connection`` 头里显式点名的头
    （RFC 9110 §7.6.1）。
    """
    names = set(HOP_BY_HOP_HEADERS)
    for name, value in headers:
        if name.lower() == "connection":
            for token in value.split(","):
                token = token.strip().lower()
                if token and token not in ("close", "keep-alive"):
                    names.add(token)
    return names


def _build_upstream_head(
    method: str,
    version: str,
    path: str,
    headers: Sequence[tuple[str, str]],
    host: str,
    port: int,
) -> bytes:
    """构造转发给上游的请求头：origin-form 请求行 + 剔除 hop-by-hop 头。

    ``Proxy-Authorization`` 一定被剔除，避免把代理凭据泄给目标服务器。
    """
    drop = _hop_by_hop_names(headers)
    lines = [f"{method} {path} {version}"]
    has_host = False
    for name, value in headers:
        if name.lower() in drop:
            continue
        if name.lower() == "host":
            has_host = True
        lines.append(f"{name}: {value}")
    if not has_host:
        lines.append(f"Host: {_host_header(host, port)}")
    lines.append("Connection: close")
    return ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1")


def _response(status: str, reason: str, body: str) -> bytes:
    """构造一段纯文本响应。"""
    payload = body.encode("utf-8")
    head = (
        f"HTTP/1.1 {status} {reason}\r\n"
        "Content-Type: text/plain; charset=utf-8\r\n"
        f"Content-Length: {len(payload)}\r\n"
        "Connection: close\r\n\r\n"
    )
    return head.encode("latin-1") + payload


def _socks_reply(code: int) -> bytes:
    """构造 SOCKS5 CONNECT 应答；bind 地址填 0.0.0.0。"""
    return bytes((5, code, 0, 1, 0, 0, 0, 0, 0, 0))


_PROXY_AUTH_REQUIRED = (
    b"HTTP/1.1 407 Proxy Authentication Required\r\n"
    b'Proxy-Authenticate: Basic realm="prism-egress"\r\n'
    b"Content-Length: 0\r\n"
    b"Connection: close\r\n\r\n"
)


def _http_proxy_user(headers: Sequence[tuple[str, str]], token: str) -> str | None:
    """校验 HTTP Proxy-Authorization；返回用户名，token 为空时返回空串。"""
    if not token:
        return ""
    for name, value in headers:
        if name.lower() != "proxy-authorization":
            continue
        scheme, _, encoded = value.partition(" ")
        if scheme.lower() != "basic":
            return None
        try:
            decoded = base64.b64decode(encoded.strip(), validate=True).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            return None
        username, separator, password = decoded.partition(":")
        if not separator or not hmac.compare_digest(password, token):
            return None
        return username
    return None


# ---------------------------------------------------------------------------
# 代理服务
# ---------------------------------------------------------------------------


async def _relay(
    client_reader: asyncio.StreamReader,
    client_writer: asyncio.StreamWriter,
    upstream_reader: asyncio.StreamReader,
    upstream_writer: asyncio.StreamWriter,
    initial: bytes = b"",
) -> None:
    """双向转发字节流：客户端 ↔ 上游。

    客户端方向先发 ``initial``（请求头之后已经读到的残余字节）。上游结束后关闭
    客户端连接，客户端方向自然结束则对上游做半关闭。
    """

    async def client_to_upstream() -> None:
        if initial:
            upstream_writer.write(initial)
            await upstream_writer.drain()
        while True:
            data = await client_reader.read(65536)
            if not data:
                break
            upstream_writer.write(data)
            await upstream_writer.drain()
        with contextlib.suppress(Exception):
            if upstream_writer.can_write_eof():
                upstream_writer.write_eof()

    async def upstream_to_client() -> None:
        while True:
            data = await upstream_reader.read(65536)
            if not data:
                break
            client_writer.write(data)
            await client_writer.drain()

    task_up = asyncio.create_task(client_to_upstream())
    task_down = asyncio.create_task(upstream_to_client())
    try:
        await task_down
    finally:
        task_up.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await task_up


def _prepare_unix_socket(path: str) -> None:
    """为固定路径的 Unix socket 清理陈旧文件；仍被监听时直接报错。"""
    if not path:
        return
    try:
        info = os.stat(path)
    except FileNotFoundError:
        return
    if not stat.S_ISSOCK(info.st_mode):
        raise OSError(f"{path} 已存在但不是 Unix socket，拒绝覆盖")
    probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    probe.settimeout(0.2)
    try:
        try:
            probe.connect(path)
        except OSError:
            os.unlink(path)
        else:
            raise OSError(f"{path} 已有代理在监听，拒绝重复启动")
    finally:
        probe.close()


class EgressProxy:
    """按白名单放行的 HTTP/SOCKS5 出口代理。"""

    def __init__(self, config: ProxyConfig) -> None:
        self._config = config
        self._rules = parse_allowlist(config.allowlist)
        self._allowed_ports = config.allowed_ports
        self._auth_token = config.auth_token
        self._rules_dir = config.rules_dir.strip()

    @property
    def rules(self) -> list[AllowRule]:
        """当前生效的白名单规则（只读副本）。"""
        return list(self._rules)

    async def start(self) -> asyncio.AbstractServer:
        """启动监听，返回 asyncio server（端口为 0 时由系统分配）。"""
        server = await asyncio.start_server(
            self._handle_client,
            self._config.bind,
            self._config.port,
        )
        logger.info(
            "出口代理已监听 bind=%s port=%s 规则数=%d",
            self._config.bind,
            self._config.port,
            len(self._rules),
        )
        return server

    async def start_unix(self) -> asyncio.AbstractServer:
        """启动 Unix socket 监听；用于没有 Docker 网络命名空间的轻量后端。"""
        path = self._config.unix_socket.strip()
        if not path:
            raise ValueError("未配置 EXECUTOR_EGRESS_SOCKET，不能启动 Unix socket 监听")
        _prepare_unix_socket(path)
        server = await asyncio.start_unix_server(self._handle_client, path=path)
        logger.info("出口代理已监听 unix_socket=%s 规则数=%d", path, len(self._rules))
        return server

    async def close(self, server: asyncio.AbstractServer) -> None:
        """关闭监听。"""
        server.close()
        with contextlib.suppress(Exception):
            await server.wait_closed()

    async def _handle_client(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        """处理一条客户端连接；异常不影响其它连接。"""
        peer = writer.get_extra_info("peername")
        is_socks = False
        try:
            first = await reader.readexactly(1)
            is_socks = first == b"\x05"
            if is_socks:
                await self._handle_socks5(reader, writer)
            else:
                await self._handle_session(reader, writer, prefix=first)
        except (ConnectionResetError, BrokenPipeError, asyncio.IncompleteReadError):
            logger.debug("客户端连接中断 peer=%s", peer)
        except ValueError as exc:
            logger.info("请求非法已拒绝 peer=%s reason=%s", peer, exc)
            with contextlib.suppress(Exception):
                if is_socks:
                    writer.write(_socks_reply(0x01))
                else:
                    writer.write(_response("400", "Bad Request", "bad request\n"))
                await writer.drain()
        except Exception:
            logger.exception("处理代理连接时发生异常 peer=%s", peer)
        finally:
            with contextlib.suppress(Exception):
                writer.close()
                await writer.wait_closed()

    async def _handle_session(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        prefix: bytes = b"",
    ) -> None:
        """读取并处理一次请求（CONNECT 隧道或普通 HTTP）。"""
        head, leftover = await _read_head(reader, prefix)
        if not head:
            return
        method, target, version, headers = parse_head(head)
        method = method.upper()
        proxy_user = _http_proxy_user(headers, self._auth_token)
        if proxy_user is None:
            logger.warning("代理认证失败 method=%s peer 无有效凭据", method)
            writer.write(_PROXY_AUTH_REQUIRED)
            await writer.drain()
            return

        if method == "CONNECT":
            host, port = _split_authority(target, default_port=None)
            path = ""
        else:
            parts = urlsplit(target)
            if parts.scheme.lower() != "http" or not parts.netloc:
                raise ValueError("只支持 absolute-URI 形式的 HTTP 请求")
            host, port = _split_authority(parts.netloc, default_port=80)
            path = parts.path or "/"
            if parts.query:
                path = f"{path}?{parts.query}"

        decision = await self._decide(host, port, proxy_user)
        if not decision.allowed or not decision.target_ips:
            logger.warning(
                "拒绝目标 method=%s user=%s host=%s port=%s reason=%s",
                method,
                proxy_user or "-",
                host,
                port,
                decision.reason,
            )
            self._record_violation("http", method, proxy_user, host, port, decision.reason)
            writer.write(_response("403", "Forbidden", "egress denied\n"))
            await writer.drain()
            return

        target_ip = decision.target_ips[0]
        try:
            upstream_reader, upstream_writer = await asyncio.wait_for(
                asyncio.open_connection(
                    target_ip,
                    port,
                    family=socket.AF_INET6 if ":" in target_ip else socket.AF_INET,
                ),
                timeout=self._config.connect_timeout,
            )
        except (OSError, TimeoutError) as exc:
            logger.warning(
                "连接上游失败 user=%s host=%s ip=%s port=%s error=%s",
                proxy_user or "-",
                host,
                target_ip,
                port,
                type(exc).__name__,
            )
            writer.write(_response("502", "Bad Gateway", "upstream unreachable\n"))
            await writer.drain()
            return

        logger.info(
            "放行目标 method=%s user=%s host=%s ip=%s port=%s",
            method,
            proxy_user or "-",
            host,
            target_ip,
            port,
        )
        try:
            if method == "CONNECT":
                writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                await writer.drain()
                await _relay(reader, writer, upstream_reader, upstream_writer, leftover)
            else:
                upstream_head = _build_upstream_head(method, version, path, headers, host, port)
                upstream_writer.write(upstream_head + leftover)
                await upstream_writer.drain()
                await _relay(reader, writer, upstream_reader, upstream_writer, b"")
        finally:
            with contextlib.suppress(Exception):
                upstream_writer.close()
                await upstream_writer.wait_closed()

    async def _handle_socks5(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        """处理 SOCKS5 CONNECT，复用同一套目标判定和可选 token 认证。"""
        nmethods = (await reader.readexactly(1))[0]
        methods = await reader.readexactly(nmethods) if nmethods else b""
        token = self._auth_token
        method = 0x02 if token else 0x00
        if method not in methods:
            writer.write(b"\x05\xff")
            await writer.drain()
            return
        writer.write(bytes((5, method)))
        await writer.drain()
        username = ""
        if token:
            sub_version = (await reader.readexactly(1))[0]
            username_len = (await reader.readexactly(1))[0]
            username = (await reader.readexactly(username_len)).decode("utf-8", "replace")
            password_len = (await reader.readexactly(1))[0]
            password = await reader.readexactly(password_len)
            if sub_version != 1 or not hmac.compare_digest(password, token.encode("utf-8")):
                writer.write(b"\x01\x01")
                await writer.drain()
                return
            writer.write(b"\x01\x00")
            await writer.drain()

        version, command, _, address_type = await reader.readexactly(4)
        if version != 5:
            raise ValueError("SOCKS5 版本非法")
        if address_type == 1:
            host = socket.inet_ntop(socket.AF_INET, await reader.readexactly(4))
        elif address_type == 4:
            host = socket.inet_ntop(socket.AF_INET6, await reader.readexactly(16))
        elif address_type == 3:
            length = (await reader.readexactly(1))[0]
            raw_host = await reader.readexactly(length)
            try:
                host = raw_host.decode("ascii")
            except UnicodeDecodeError as exc:
                raise ValueError("SOCKS5 域名不是 ASCII") from exc
        else:
            writer.write(_socks_reply(0x08))
            await writer.drain()
            return

        port = int.from_bytes(await reader.readexactly(2), "big")
        if command != 1:
            writer.write(_socks_reply(0x07))
            await writer.drain()
            return

        decision = await self._decide(host, port, username)
        if not decision.allowed or not decision.target_ips:
            logger.warning(
                "拒绝目标 method=SOCKS5 user=%s host=%s port=%s reason=%s",
                username or "-",
                host,
                port,
                decision.reason,
            )
            self._record_violation("socks5", "CONNECT", username, host, port, decision.reason)
            code = 0x04 if decision.reason == "dns-failure" else 0x02
            writer.write(_socks_reply(code))
            await writer.drain()
            return

        target_ip = decision.target_ips[0]
        try:
            upstream_reader, upstream_writer = await asyncio.wait_for(
                asyncio.open_connection(
                    target_ip,
                    port,
                    family=socket.AF_INET6 if ":" in target_ip else socket.AF_INET,
                ),
                timeout=self._config.connect_timeout,
            )
        except (OSError, TimeoutError) as exc:
            logger.warning(
                "连接上游失败 user=%s host=%s ip=%s port=%s error=%s",
                username or "-",
                host,
                target_ip,
                port,
                type(exc).__name__,
            )
            code = 0x05 if isinstance(exc, ConnectionRefusedError) else 0x04
            writer.write(_socks_reply(code))
            await writer.drain()
            return

        writer.write(_socks_reply(0x00))
        await writer.drain()
        logger.info(
            "放行目标 method=SOCKS5 user=%s host=%s ip=%s port=%s",
            username or "-",
            host,
            target_ip,
            port,
        )
        try:
            await _relay(reader, writer, upstream_reader, upstream_writer, b"")
        finally:
            with contextlib.suppress(Exception):
                upstream_writer.close()
                await upstream_writer.wait_closed()

    def _record_violation(
        self,
        protocol: str,
        method: str,
        user: str,
        host: str,
        port: int,
        reason: str,
    ) -> None:
        """把一次策略拒绝追加到 JSONL 审计文件；失败不影响代理响应。"""
        path = self._config.event_log.strip()
        if not path:
            return
        event = {
            "type": "egress_denied",
            "time": datetime.now(UTC).isoformat(),
            "protocol": protocol,
            "method": method,
            "user": user or "",
            "host": host,
            "port": port,
            "reason": reason,
        }
        try:
            with open(path, "a", encoding="utf-8") as handle:
                handle.write(json.dumps(event, ensure_ascii=False) + "\n")
        except OSError as exc:
            logger.warning("写入出口拒绝事件失败 path=%s error=%s", path, type(exc).__name__)

    def _rules_for_user(self, user: str) -> list[AllowRule]:
        """按 job id 读取每任务规则文件；配置了目录时缺失即拒绝。"""
        if not self._rules_dir:
            return self._rules
        if not user or any(
            ch not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for ch in user
        ):
            return []
        try:
            raw = (Path(self._rules_dir) / f"{user}.rules").read_text(encoding="utf-8")
        except OSError:
            return []
        return parse_allowlist(raw)

    async def _decide(self, host: str, port: int, user: str) -> Decision:
        """解析目标 IP 并做放行判定。"""
        ips = await asyncio.to_thread(resolve_target_ip, host)
        if not ips:
            return Decision(False, "dns-failure")
        rules = self._rules_for_user(user)
        return evaluate_target(host, port, rules, self._allowed_ports, ips)


# ---------------------------------------------------------------------------
# 进程入口
# ---------------------------------------------------------------------------


def load_config(env: Mapping[str, str] | None = None) -> ProxyConfig:
    """从环境变量读取配置；非法值回退到默认值并记 warning。"""
    source: Mapping[str, str] = os.environ if env is None else env

    port = DEFAULT_PORT
    raw_port = (source.get(ENV_PORT) or "").strip()
    if raw_port:
        if raw_port.isdigit() and 1 <= int(raw_port) <= 65535:
            port = int(raw_port)
        else:
            logger.warning("%s 非法，回退到默认值 %s", ENV_PORT, DEFAULT_PORT)

    timeout = DEFAULT_CONNECT_TIMEOUT
    raw_timeout = (source.get(ENV_CONNECT_TIMEOUT) or "").strip()
    if raw_timeout:
        try:
            parsed_timeout = float(raw_timeout)
        except ValueError:
            logger.warning("%s 非法，回退到默认值 %s", ENV_CONNECT_TIMEOUT, DEFAULT_CONNECT_TIMEOUT)
        else:
            if parsed_timeout > 0:
                timeout = parsed_timeout
            else:
                logger.warning("%s 必须大于 0，回退到默认值 %s", ENV_CONNECT_TIMEOUT, DEFAULT_CONNECT_TIMEOUT)

    level = (source.get(ENV_LOG_LEVEL) or "").strip().upper() or DEFAULT_LOG_LEVEL
    if level not in logging.getLevelNamesMapping():
        logger.warning("%s 非法，回退到默认值 %s", ENV_LOG_LEVEL, DEFAULT_LOG_LEVEL)
        level = DEFAULT_LOG_LEVEL

    return ProxyConfig(
        allowlist=source.get(ENV_ALLOWLIST, DEFAULT_ALLOWLIST) or "",
        bind=(source.get(ENV_BIND) or "").strip() or DEFAULT_BIND,
        port=port,
        unix_socket=(source.get(ENV_SOCKET) or "").strip(),
        allowed_ports=parse_allowed_ports(source.get(ENV_ALLOWED_PORTS, DEFAULT_ALLOWED_PORTS)),
        connect_timeout=timeout,
        log_level=level,
        auth_token=(source.get(ENV_TOKEN) or "").strip(),
        event_log=(source.get(ENV_EVENT_LOG) or "").strip(),
        rules_dir=(source.get(ENV_RULES_DIR) or "").strip(),
    )


async def _serve(config: ProxyConfig) -> None:
    """启动服务并等待退出信号。"""
    proxy = EgressProxy(config)
    server = await proxy.start()
    unix_server = await proxy.start_unix() if config.unix_socket else None
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        _install_signal_handler(loop, sig, stop)
    try:
        await stop.wait()
    finally:
        await proxy.close(server)
        if unix_server is not None:
            await proxy.close(unix_server)
        logger.info("出口代理已停止")


def _install_signal_handler(loop: asyncio.AbstractEventLoop, sig: signal.Signals, stop: asyncio.Event) -> None:
    """注册退出信号；Windows 上 ``add_signal_handler`` 不可用时退回 signal.signal。"""
    try:
        loop.add_signal_handler(sig, stop.set)
    except (NotImplementedError, AttributeError, RuntimeError, ValueError):
        with contextlib.suppress(ValueError, OSError):
            signal.signal(sig, lambda *_: loop.call_soon_threadsafe(stop.set))


def main() -> None:
    """进程入口：读取环境变量、启动代理、收到信号后干净退出。"""
    config = load_config()
    logging.basicConfig(
        level=config.log_level,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    logger.setLevel(config.log_level)
    try:
        asyncio.run(_serve(config))
    except KeyboardInterrupt:
        logger.info("出口代理已停止")


if __name__ == "__main__":
    main()

"""隧道能力白名单（tunnel_policy）。

规则只有一条：**隧道只承载「用对端 Agent」，不承载「远程管理对端」**。
所以这里用「前缀 + 方法」白名单，且在隧道入口统一判一次——
散在业务路由里判，早晚会漏掉一条新加的管理端点。

判定顺序是「先拒后许」：

1. 形态检查（路径必须是绝对路径、不许 `..` / 反斜杠 / 编码绕过）；
2. 硬拒绝前缀（治理、身份、凭据、桥自身）——即使方法在白名单里也拒；
3. 明确允许的 (方法, 路径正则)；
4. 其余一律 403。

403 一律不带细节：告诉对方「这条路不在白名单里」等于告诉对方「这条路由存在」。
"""

from __future__ import annotations

import re
from urllib.parse import unquote

# 硬拒绝：整棵子树都不许过隧道（含只读）。
DENY_PREFIXES: tuple[str, ...] = (
    "/api/v1/bridge",  # 隧道里套隧道 = 跳板
    "/api/v1/identity",
    "/api/v1/admin",
    "/api/v1/governance",
    "/api/v1/api-keys",
    "/api/v1/mcp",
    "/api/v1/connectors",
    "/api/v1/connector",
    "/api/v1/secrets",
    "/api/v1/tenants",
    "/api/v1/auth",
    "/api/v1/users",
    "/api/v1/invitations",
    "/api/v1/oauth",
    "/api/v1/setup",
    "/api/v1/workflows",
    "/api/v1/tools",
    "/api/v1/plugins",
    "/api/v1/channels",
    "/api/v1/backup",
    "/api/v1/usage",
    "/api/v1/models",
    "/api/openapi.json",
    "/docs",
    "/redoc",
)

# 明确允许的读写面。正则只匹配整条路径（`fullmatch`）。
ALLOWED_ROUTES: tuple[tuple[frozenset[str], str], ...] = (
    (frozenset({"GET"}), r"/api/v1/agents"),
    (frozenset({"GET"}), r"/api/v1/agents/[A-Za-z0-9_-]{1,64}"),
    (frozenset({"GET"}), r"/api/v1/conversations"),
    (frozenset({"GET"}), r"/api/v1/conversations/[A-Za-z0-9_-]{1,64}"),
    (frozenset({"GET"}), r"/api/v1/conversations/[A-Za-z0-9_-]{1,64}/messages"),
    (
        frozenset({"POST"}),
        r"/api/v1/conversations/[A-Za-z0-9_-]{1,64}/messages(/stream)?",
    ),
    (frozenset({"GET"}), r"/api/v1/runs/[A-Za-z0-9_-]{1,64}"),
    (frozenset({"GET"}), r"/api/v1/runs/[A-Za-z0-9_-]{1,64}/events"),
    (frozenset({"GET"}), r"/api/v1/runs/[A-Za-z0-9_-]{1,64}/events/stream"),
    (frozenset({"GET"}), r"/api/v1/artifacts(/[A-Za-z0-9_./-]{0,300})?"),
    (frozenset({"GET"}), r"/api/v1/agents/[A-Za-z0-9_-]{1,64}/avatar"),
    # 远程审批：发起侧要能看到「对端在等谁批」并代为点批准/拒绝。
    # 只放行「查」与「批/拒/答」，**不放行**审批流定义与策略。
    (frozenset({"GET"}), r"/api/v1/approvals"),
    (frozenset({"GET"}), r"/api/v1/approvals/[A-Za-z0-9_-]{1,64}"),
    (
        frozenset({"POST"}),
        r"/api/v1/approvals/[A-Za-z0-9_-]{1,64}/(approve|reject|answer)",
    ),
)

_COMPILED = tuple((methods, re.compile(pattern)) for methods, pattern in ALLOWED_ROUTES)


class TunnelDenied(PermissionError):
    """请求不在白名单内（对外一律 403，不解释细节）。"""


def normalize_path(path: str) -> str:
    """把隧道请求里的路径归一化；不合法直接抛 `TunnelDenied`。"""
    if not isinstance(path, str) or not path.startswith("/"):
        raise TunnelDenied("路径必须以 / 开头")
    if "\\" in path or "\x00" in path or "\r" in path or "\n" in path:
        raise TunnelDenied("路径含非法字符")
    # 先按 URL 解码再判——否则 `%2e%2e` 能骗过前缀匹配、却仍被下游路由解析成 ..
    decoded = unquote(path)
    if ".." in decoded or "\\" in decoded:
        raise TunnelDenied("路径不允许包含 ..")
    if not decoded.startswith("/"):
        raise TunnelDenied("路径必须以 / 开头")
    # 折叠重复斜杠：`//api/v1/agents` 在白名单里不匹配，但下游可能接受
    collapsed = re.sub(r"/{2,}", "/", decoded)
    return collapsed


def check(method: str, path: str) -> str:
    """判定一条隧道请求；允许则返回归一化路径，否则抛 `TunnelDenied`。"""
    normalized = normalize_path(path)
    upper = (method or "").upper()
    if upper not in {"GET", "POST"}:
        raise TunnelDenied("方法不允许")
    for prefix in DENY_PREFIXES:
        if normalized == prefix or normalized.startswith(prefix + "/"):
            raise TunnelDenied("路径不在白名单内")
    for methods, pattern in _COMPILED:
        if upper in methods and pattern.fullmatch(normalized):
            return normalized
    raise TunnelDenied("路径不在白名单内")


def is_allowed(method: str, path: str) -> bool:
    try:
        check(method, path)
    except TunnelDenied:
        return False
    return True

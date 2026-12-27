"""服务端出口白名单的解析与收窄。

模型、工具定义和请求参数都不能携带网络策略；这里只读取服务端配置或
服务端维护的动态规则。全局白名单是上限，工具白名单和命令前缀规则只能
继续收窄，不能扩大。
"""

from __future__ import annotations

import json

from app.core.config import settings
from app.core.errors import AppError, ErrorCode


def parse_global_allowlist() -> list[str]:
    return [item.strip().lower() for item in (settings.executor_egress_allowlist or "").split(",") if item.strip()]


def effective_tool_allowlist(
    tool_name: str,
    global_allowlist: list[str] | None = None,
) -> list[str]:
    """按服务端工具映射收窄全局白名单。"""
    base = parse_global_allowlist() if global_allowlist is None else global_allowlist
    raw = (settings.executor_egress_tool_allowlists or "").strip()
    if not raw:
        return base
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise AppError(
            ErrorCode.EXECUTOR_ERROR,
            "EXECUTOR_EGRESS_TOOL_ALLOWLISTS 不是合法 JSON",
            status_code=500,
        ) from exc
    if not isinstance(parsed, dict):
        raise AppError(
            ErrorCode.EXECUTOR_ERROR,
            "EXECUTOR_EGRESS_TOOL_ALLOWLISTS 必须是 JSON 对象且值为字符串",
            status_code=500,
        )
    mapping: dict[str, list[str]] = {}
    for key, value in parsed.items():
        if not isinstance(key, str) or not isinstance(value, str):
            raise AppError(
                ErrorCode.EXECUTOR_ERROR,
                "EXECUTOR_EGRESS_TOOL_ALLOWLISTS 必须是 JSON 对象且值为字符串",
                status_code=500,
            )
        mapping[key] = [item.strip().lower() for item in value.split(",") if item.strip()]
    if tool_name not in mapping:
        return base
    selected = mapping[tool_name]
    if not selected:
        raise AppError(
            ErrorCode.EXECUTOR_ERROR,
            f"工具 {tool_name} 的 EXECUTOR_EGRESS_TOOL_ALLOWLISTS 不能为空",
            status_code=500,
        )
    global_set = set(base)
    if any(rule not in global_set for rule in selected):
        raise AppError(
            ErrorCode.EXECUTOR_ERROR,
            f"工具 {tool_name} 的 EXECUTOR_EGRESS_TOOL_ALLOWLISTS 必须是 EXECUTOR_EGRESS_ALLOWLIST 的子集",
            status_code=500,
        )
    return selected


def static_command_entries(tool_name: str) -> list[dict] | None:
    """返回该工具的静态命令前缀条目；没有配置时返回 None。"""
    raw = (settings.executor_egress_command_allowlists or "").strip()
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise AppError(
            ErrorCode.EXECUTOR_ERROR,
            "EXECUTOR_EGRESS_COMMAND_ALLOWLISTS 不是合法 JSON",
            status_code=500,
        ) from exc
    if not isinstance(parsed, dict):
        raise AppError(
            ErrorCode.EXECUTOR_ERROR,
            "EXECUTOR_EGRESS_COMMAND_ALLOWLISTS 的格式必须是 {工具名: [{prefix, allowlist}]}",
            status_code=500,
        )
    entries = parsed.get(tool_name)
    if entries is None:
        return None
    if not isinstance(entries, list):
        raise AppError(
            ErrorCode.EXECUTOR_ERROR,
            "EXECUTOR_EGRESS_COMMAND_ALLOWLISTS 的格式必须是 {工具名: [{prefix, allowlist}]}",
            status_code=500,
        )
    return entries


def apply_command_entries(
    tool_name: str,
    command: str,
    tool_allowlist: list[str],
    entries: list[dict],
    *,
    source: str = "EXECUTOR_EGRESS_COMMAND_ALLOWLISTS",
) -> list[str]:
    """按命令前缀收窄；最长匹配前缀生效。"""
    normalized = command.lstrip()
    tool_rules = set(tool_allowlist)
    matched_prefix = ""
    matched: list[str] | None = None
    for item in entries:
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("prefix"), str)
            or not isinstance(item.get("allowlist"), str)
            or not item["prefix"]
        ):
            raise AppError(
                ErrorCode.EXECUTOR_ERROR,
                f"{source} 的格式必须是 [{{prefix, allowlist}}]",
                status_code=500,
            )
        command_rules = [part.strip().lower() for part in item["allowlist"].split(",") if part.strip()]
        if not command_rules:
            raise AppError(
                ErrorCode.EXECUTOR_ERROR,
                f"工具 {tool_name} 的 {source} 条目不能为空",
                status_code=500,
            )
        if any(rule not in tool_rules for rule in command_rules):
            raise AppError(
                ErrorCode.EXECUTOR_ERROR,
                f"工具 {tool_name} 的 {source} 必须是当前工具白名单的子集",
                status_code=500,
            )
        if normalized.startswith(item["prefix"]) and len(item["prefix"]) > len(matched_prefix):
            matched_prefix = item["prefix"]
            matched = command_rules
    return matched if matched is not None else tool_allowlist

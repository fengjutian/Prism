"""把 MCP 服务器上的工具同步进注册表（MCP 市场与连接器共用）。

抽出来的原因：``api/v1/tools/mcp.py`` 与连接器走的是**同一条**注册链
（``ToolRegistry`` + ``tool_definitions`` + 审计），差别只在
``config`` 里多一个来源标记。复制一遍意味着两处以后会漂移。
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any, Protocol

from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.schemas.dto import McpSyncResult, ToolRead
from app.services.audit.service import AuditService
from app.services.tooling.core.registry import ToolRegistry, assert_valid_schema


class RemoteTool(Protocol):
    """MCP ``tools/list`` 返回的项（只需要这两个字段）。"""

    @property
    def name(self) -> str: ...

    @property
    def description(self) -> str: ...

    @property
    def input_schema(self) -> dict[str, Any]: ...


def mcp_tool_name(server_name: str, remote_name: str) -> str:
    """把「服务器名 + 远程工具名」压成合法的本地工具名。"""
    raw = f"{server_name}.{remote_name}".lower()
    cleaned = re.sub(r"[^a-z0-9_.-]", "-", raw).strip("-.")
    if not cleaned or not cleaned[0].isalpha():
        cleaned = f"mcp-{cleaned}"
    return cleaned[:64]


def sync_server_tools(
    db: Session,
    *,
    server_name: str,
    remote_tools: Iterable[RemoteTool],
    actor: str,
    extra_config: dict[str, Any] | None = None,
) -> McpSyncResult:
    """幂等地把一批远程工具注册/更新到 ``tool_definitions``。"""
    registry = ToolRegistry(db)
    audit = AuditService(db)
    result = McpSyncResult(server=server_name)
    pending = []

    for remote in remote_tools:
        name = mcp_tool_name(server_name, remote.name)
        try:
            assert_valid_schema(remote.input_schema)
        except AppError as exc:
            result.skipped.append(f"{remote.name}: {exc.message}")
            continue

        tool = registry.get_by_name(name)
        action = "tool.update" if tool is not None else "tool.register"
        if tool is None:
            from app.models.entities import ToolDefinition

            tool = ToolDefinition(name=name)
            db.add(tool)

        tool.description = remote.description
        tool.input_schema = remote.input_schema
        tool.execution_type = "mcp"
        tool.config = {"server": server_name, "tool": remote.name, **(extra_config or {})}
        audit.record(
            action=action,
            actor=actor,
            resource=f"tool:{name}",
            decision="allow",
            # 文案必须留在这里：后端 i18n 词表按 audit.record 的关键字扫描，
            # 抽到变量里会让词表里的 key 变成「源码里已经不存在的文案」。
            reason=f"同步 MCP 服务器 {server_name}",
            detail={"server": server_name, "remote_tool": remote.name},
        )
        pending.append(tool)

    db.commit()
    result.registered = [ToolRead.model_validate(tool) for tool in pending]
    return result

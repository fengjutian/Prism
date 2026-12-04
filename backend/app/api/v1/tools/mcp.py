"""MCP 服务器工具同步。

同步进来的工具依然完整走「注册表 → Schema → Policy → 审计 → 执行」；
MCP 服务器本身只能由运维在 `MCP_SERVERS` 里声明，或由平台超管从 MCP 市场
装进受管目录。

⚠️ `app/api/v1/tools/mcp_servers.py` 必须在本包**之前**注册（见 `app/api/router.py`）：
`/mcp/servers/{name}/install` 与这里的 `/mcp/servers/{server_name}/sync`
同属一层，顺序反了会被对方的路径参数吃掉。
"""

from __future__ import annotations

import asyncio
import contextlib
import re

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.contracts import CONFLICT_ERRORS
from app.api.deps import principal_actor, require_permission
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.security import WRITE_TOOLS, Principal
from app.db.session import get_db
from app.models.entities import ToolDefinition
from app.schemas.dto import McpSyncResult, ToolRead
from app.services.audit.service import AuditService
from app.services.integrations.mcp_client import McpError, build_client
from app.services.integrations.mcp_servers import TRANSPORT_HTTP, resolve_mcp_server
from app.services.tooling.tool_registry import ToolRegistry, assert_valid_schema

router = APIRouter()


def mcp_tool_name(server_name: str, remote_name: str) -> str:
    """把「服务器名 + 远程工具名」压成合法的本地工具名。"""
    raw = f"{server_name}.{remote_name}".lower()
    cleaned = re.sub(r"[^a-z0-9_.-]", "-", raw).strip("-.")
    if not cleaned or not cleaned[0].isalpha():
        cleaned = f"mcp-{cleaned}"
    return cleaned[:64]


@router.post(
    "/mcp/servers/{server_name}/sync",
    response_model=McpSyncResult,
    responses=CONFLICT_ERRORS,
)
async def sync_mcp_server(
    server_name: str,
    principal: Principal = Depends(require_permission(WRITE_TOOLS)),
    db: Session = Depends(get_db),
):
    """把某个 MCP 服务器上的工具同步进注册表。"""
    server = resolve_mcp_server(server_name)
    if server is None:
        raise AppError(ErrorCode.NOT_FOUND, f"MCP 服务器 {server_name} 未配置", status_code=404)

    # 按传输各用各的上限：http 的单请求上限与 stdio 的整体上限不是一回事。
    if server.transport == TRANSPORT_HTTP:
        timeout = min(settings.mcp_http_timeout_seconds, server.timeout_seconds)
    else:
        timeout = min(settings.mcp_timeout_seconds, server.timeout_seconds)
    # 按传输选客户端：stdio 起子进程，streamable-http 发 HTTP 请求。
    client = build_client(server, timeout=timeout)
    try:
        await asyncio.wait_for(client.start(), timeout=timeout)
        remote_tools = await asyncio.wait_for(client.list_tools(), timeout=timeout)
    except TimeoutError as exc:
        raise AppError(ErrorCode.TOOL_TIMEOUT, "列举 MCP 工具超时", status_code=504) from exc
    except McpError as exc:
        raise AppError(
            ErrorCode.MCP_ERROR, f"连接 MCP 服务器失败：{exc.message}", status_code=502
        ) from exc
    finally:
        with contextlib.suppress(Exception):
            await asyncio.shield(client.close())

    registry = ToolRegistry(db)
    audit = AuditService(db)
    result = McpSyncResult(server=server_name)
    pending: list[ToolDefinition] = []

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
            tool = ToolDefinition(name=name)
            db.add(tool)

        tool.description = remote.description
        tool.input_schema = remote.input_schema
        tool.execution_type = "mcp"
        tool.config = {"server": server_name, "tool": remote.name}
        audit.record(
            action=action,
            actor=principal_actor(principal),
            resource=f"tool:{name}",
            decision="allow",
            reason=f"同步 MCP 服务器 {server_name}",
            detail={"server": server_name, "remote_tool": remote.name},
        )
        pending.append(tool)

    db.commit()
    result.registered = [ToolRead.model_validate(tool) for tool in pending]
    return result

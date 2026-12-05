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

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.contracts import CONFLICT_ERRORS
from app.api.deps import principal_actor, require_permission
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.security import WRITE_TOOLS, Principal
from app.db.session import get_db
from app.schemas.dto import McpSyncResult
from app.services.integrations.mcp_client import McpError, build_client
from app.services.integrations.mcp_servers import TRANSPORT_HTTP, resolve_mcp_server
from app.services.integrations.mcp_sync import mcp_tool_name, sync_server_tools

router = APIRouter()

# 供既有调用方/测试继续按老路径引用（实现在 services/integrations/mcp_sync.py）
__all__ = ["mcp_tool_name", "router", "sync_mcp_server"]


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

    return sync_server_tools(
        db,
        server_name=server_name,
        remote_tools=remote_tools,
        actor=principal_actor(principal),
    )

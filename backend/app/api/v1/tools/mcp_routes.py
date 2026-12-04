"""MCP 服务器管理接口：清单、市场、安装、卸载、工具预览。

**权限分成两半**（理由见 `app/services/integrations/mcp_market.py` 的模块说明）：

- 浏览（服务器清单、市场条目、工具预览）只要 ``read``——市场里放什么
  不影响看的人能不能执行它；
- 安装、卸载只给**平台超管**。租户管理员有 ``write:tools``，但那是
  「注册工具」的权限，不该顺带变成宿主级代码执行。

一条 MCP 服务器清单里的 ``command`` 就是**一次任意进程启动**。所以这里
**没有任何接口能写入 command / args / env**：租户侧只能引用服务器名。

路由顺序：``/mcp/market`` 这类固定路径必须排在带路径参数的路由之前，
FastAPI 按注册顺序匹配，否则 ``market`` 会被当成 ``{name}``。
"""

from __future__ import annotations

import asyncio
import contextlib

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import (
    get_db,
    get_principal,
    principal_actor,
    require_permission,
    require_platform_admin,
)
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, Principal
from app.schemas.dto import (
    McpMarketEntryRead,
    McpMarketRead,
    McpServerListRead,
    McpServerRead,
)
from app.services.audit.service import AuditService
from app.services.integrations.mcp_client import McpError, build_client
from app.services.integrations.mcp_market import discover_market, install, uninstall
from app.services.integrations.mcp_pool import get_mcp_pool
from app.services.integrations.mcp_servers import TRANSPORT_HTTP, list_mcp_servers, resolve_mcp_server

router = APIRouter(prefix="/api/v1/mcp", tags=["mcp"], dependencies=[Depends(get_principal)])


@router.get("/servers", response_model=McpServerListRead)
def list_servers(principal: Principal = Depends(require_permission(READ))):
    """列出全部 MCP 服务器：运维用环境变量声明的 + 平台超管装进来的。

    两处收紧，口径与插件目录一致：

    - **只列环境变量的名，不列值**——值是凭据；
    - **命令行只给平台超管看**。`command` / `args` 里是宿主机的可执行文件与
      路径，插件目录接口压根就没有 `command` 字段（见 `PluginRead`），
      同一个「列出可扩展单元」的接口不该一个给一个不给。
    """
    visible = principal.platform_admin
    servers: list[McpServerRead] = []
    for spec in list_mcp_servers():
        item = spec.to_read()
        if not visible:
            item["command"] = ""
            item["args"] = []
            # 地址里可能带着凭据（例如 query 里的 token），与命令行同口径。
            item["url"] = ""
        servers.append(McpServerRead(**item))
    return McpServerListRead(servers=servers)


@router.get("/market", response_model=McpMarketRead)
def list_market(principal: Principal = Depends(require_permission(READ))):
    """列出市场条目。只读——看市场不需要任何写权限。

    **命令行与地址只给平台超管看**，口径与 ``GET /mcp/servers`` 一致：
    市场条目里的 ``command`` 是宿主机的可执行文件，``url`` 里可能带着
    token（query 参数），两者都不该随一次只读列表出去。
    """
    visible = principal.platform_admin
    entries: list[McpMarketEntryRead] = []
    for entry in discover_market():
        item = entry.to_read()
        if not visible:
            item["command"] = ""
            item["args"] = []
            item["url"] = ""
        entries.append(McpMarketEntryRead(**item))
    return McpMarketRead(entries=entries)


@router.post("/servers/{name}/install", response_model=McpServerRead)
def install_server(
    name: str,
    principal: Principal = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    """把市场条目装进受管目录。**平台超管专用。**"""
    spec = install(name)
    AuditService(db).record(
        action="mcp.server.install",
        actor=principal_actor(principal),
        resource=f"mcp:{name}",
        decision="allow",
        reason="从 MCP 市场安装服务器",
        detail={"server": name, "command": spec.command, "source": spec.source},
    )
    db.commit()
    return McpServerRead(**spec.to_read())


@router.delete("/servers/{name}", status_code=204)
async def uninstall_server(
    name: str,
    principal: Principal = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    """从受管目录移除已安装的 MCP 服务器。**平台超管专用。**"""
    uninstall(name)
    # 服务器没了，它那条连接也该关掉——否则池里还留着没人用的子进程。
    await get_mcp_pool().reset(name)
    AuditService(db).record(
        action="mcp.server.uninstall",
        actor=principal_actor(principal),
        resource=f"mcp:{name}",
        decision="allow",
        reason="从受管目录卸载 MCP 服务器",
        detail={"server": name},
    )
    db.commit()


@router.post("/servers/{name}/tools/preview")
async def preview_tools(
    name: str,
    principal: Principal = Depends(require_permission(READ)),
):
    """连上去列出这个服务器提供的工具（名字 + 描述）。

    **只读**：不写数据库、不注册工具、不改任何状态。想看工具长什么样，
    不该顺手就把它变成租户里可调用的工具——那要走
    ``POST /mcp/servers/{name}/sync``。
    """
    server = resolve_mcp_server(name)
    if server is None:
        raise AppError(ErrorCode.NOT_FOUND, f"MCP 服务器 {name} 未配置", status_code=404)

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

    return {
        "server": name,
        "tools": [{"name": item.name, "description": item.description} for item in remote_tools],
    }

"""工具域：注册表 / 本地插件 / 受控调用 / 产物 / MCP 同步。

⚠️ 注册顺序有语义：`plugins` 里是 `/tools/plugins*` 这类**字面路径**，
必须排在 `registry` 的 `/tools/{tool_id}` 之前，否则会被当成 `tool_id`。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.contracts import COMMON_ERRORS
from app.api.deps import get_principal
from app.api.v1.tools import (
    artifacts,
    browser,
    connectors,
    connectors_oauth,
    invocations,
    invoke,
    mcp,
    plugins,
    registry,
    workspace,
)

router = APIRouter(
    prefix="/api/v1",
    responses=COMMON_ERRORS,
    dependencies=[Depends(get_principal)],
)

# 字面路径先于路径参数——顺序不能改。
router.include_router(plugins.router)
router.include_router(registry.router)
router.include_router(invoke.router)
# 调用记录先于产物：/tool-invocations* 与 /artifacts* 是两条入口，
# 顺序与拆分前保持一致。
router.include_router(invocations.router)
router.include_router(artifacts.router)
router.include_router(mcp.router)
router.include_router(connectors.router)
router.include_router(connectors_oauth.router)
# /browser/sessions 与 /tools* 不冲突，放最后即可。
router.include_router(browser.router)
# 工作目录浏览：/agents/{id}/workspace*，与 agents 包的路径不冲突。
router.include_router(workspace.router)

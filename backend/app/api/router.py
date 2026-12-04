"""路由注册表：全站唯一的注册点。

为什么要有这个文件：

1. **顺序是语义的一部分。** FastAPI 按注册顺序匹配，`/tools/plugins/market`
   会被 `/tools/{tool_id}` 抢走、`/mcp/servers/{name}/install` 会被
   `/mcp/servers/{server_name}/sync` 抢走。这些约束以前散在 `main.py` 的注释里，
   谁重排一下 import 就可能静默失效；现在它们和对应的 include 写在一起。
2. **`main.py` 只该负责启动。** 应用装配（lifespan、中间件、异常处理、路由）
   里最啰嗦的一层收在这里，加一个域就加一行。
3. **上传端点的降级只在这里发生。** 依赖 `python-multipart` 的五个入口统一走
   `app/api/uploads.py`，不再每处抄一遍 `find_spec` 判断。

新增端点时的落点：`v1/<域>/` 下起模块，由该域 `__init__.py` 组装，
最后在本文件按需加一行 `app.include_router(...)`。
"""

from __future__ import annotations

from fastapi import FastAPI

from app.api.v1.governance.abac_routes import router as abac_router
from app.api.v1.operations.admin_routes import router as admin_router
from app.api.v1.agents.agent_release_routes import router as agent_release_router
from app.api.v1.agents.agent_template_routes import router as agent_template_router
from app.api.v1.agents.agent_version_routes import router as agent_version_router
from app.api.v1.governance.approval_flow_routes import router as approval_flow_router
from app.api.v1.governance.approval_routes import router as approval_router
from app.api.v1.identity.auth_routes import router as auth_router
from app.api.v1.agents.avatar_routes import router as avatar_router
from app.api.v1.agents.avatar_upload import router as avatar_upload_router
from app.api.v1.agents.avatar_upload import unavailable_router as avatar_upload_unavailable
from app.api.v1.operations.backup_routes import router as backup_router
from app.api.v1.integrations.channel_admin_routes import router as channel_admin_router
from app.api.v1.integrations.channel_routes import router as channel_router
from app.api.v1.integrations.channel_webhook_routes import router as channel_webhook_router
from app.api.v1.conversations.conversation_version_routes import router as conversation_version_router
from app.api.v1.execution.cron_routes import router as cron_router
from app.api.v1.agents.expert_market_routes import router as expert_market_router
from app.api.v1.integrations.gateway_routes import router as gateway_router
from app.api.v1.execution.git_routes import router as git_router
from app.api.v1.governance.governance_routes import router as governance_router
from app.api.v1.identity.impersonation_routes import router as impersonation_router
from app.api.v1.identity.invitation_routes import router as invitation_router
from app.api.v1.knowledge.knowledge_routes import router as knowledge_router
from app.api.v1.knowledge.knowledge_upload import router as knowledge_upload_router
from app.api.v1.knowledge.knowledge_upload import unavailable_router as knowledge_upload_unavailable
from app.api.v1.tools.mcp_market_upload import router as mcp_market_upload_router
from app.api.v1.tools.mcp_market_upload import unavailable_router as mcp_market_upload_unavailable
from app.api.v1.tools.mcp_routes import router as mcp_router
from app.api.v1.knowledge.memory_routes import router as memory_router
from app.api.v1.integrations.model_download_routes import router as model_download_router
from app.api.v1.integrations.model_routes import router as model_router
from app.api.v1.identity.oauth_routes import router as oauth_router
from app.api.v1.agents.persona_routes import router as persona_router
from app.api.v1.tools.plugin_market_routes import router as plugin_market_router
from app.api.v1.tools.plugin_market_upload import router as plugin_market_upload_router
from app.api.v1.tools.plugin_market_upload import unavailable_router as plugin_market_upload_unavailable
from app.api.v1.identity.preference_routes import router as preference_router
from app.api.v1.identity.profile_routes import router as profile_router
from app.api.v1.execution.run_routes import router as run_router
from app.api.v1.operations.runtime_settings_routes import router as runtime_settings_router
from app.api.v1.knowledge.search_routes import router as search_router
from app.api.v1.governance.secret_routes import router as secret_router
from app.api.v1.operations.setup_routes import router as setup_router
from app.api.v1.tools.skill_package_routes import router as skill_package_router
from app.api.v1.tools.skill_package_upload import router as skill_package_upload_router
from app.api.v1.tools.skill_package_upload import unavailable_router as skill_package_upload_unavailable
from app.api.v1.tools.skill_routes import router as skill_router
from app.api.v1.conversations.slash_routes import router as slash_router
from app.api.v1.identity.team_routes import router as team_router
from app.api.v1.identity.tenant_routes import router as tenant_router
from app.api.v1.execution.terminal_routes import router as terminal_router
from app.api.v1.tools.tool_catalog_routes import router as tool_catalog_router
from app.api.uploads import include_upload_router
from app.api.v1.operations.usage_routes import router as usage_router
from app.api.v1 import agents as v1_agents
from app.api.v1 import conversations as v1_conversations
from app.api.v1 import governance as v1_governance
from app.api.v1 import tools as v1_tools
from app.api.v1.operations.version_routes import router as version_router
from app.api.v1.execution.workflow_routes import router as workflow_router
from app.api.v1.integrations.ws_routes import router as ws_router


def register_routers(app: FastAPI) -> None:
    """把所有路由按既定顺序挂到应用上。"""

    # ── 核心资源：Agent / 会话 / 工具 / 治理 ───────────────────────────────
    app.include_router(v1_agents.router)
    app.include_router(v1_conversations.router)

    # 插件市场必须排在 tools **前面**：否则 /tools/plugins/market 会被
    # /tools/{tool_id} 抢先接走。同理 MCP 服务器管理必须先于 tools 的
    # /mcp/servers/{server_name}/sync。
    app.include_router(plugin_market_router)
    app.include_router(mcp_router)

    app.include_router(v1_tools.router)
    app.include_router(v1_governance.router)
    app.include_router(tool_catalog_router)

    # ── 身份与组织 ─────────────────────────────────────────────────────────
    app.include_router(auth_router)
    # 首启向导：这两个端点**免认证**（首启时系统里还没有凭据），
    # 鉴权由端点自己严格条件化（见 api/v1/operations/setup_routes.py 的模块说明）。
    app.include_router(setup_router)
    app.include_router(team_router)
    app.include_router(invitation_router)
    app.include_router(impersonation_router)
    app.include_router(tenant_router)
    app.include_router(oauth_router)
    app.include_router(admin_router)

    # ── 执行与编排 ─────────────────────────────────────────────────────────
    app.include_router(run_router)
    app.include_router(workflow_router)
    app.include_router(cron_router)
    app.include_router(slash_router)
    app.include_router(terminal_router)

    # ── Agent 扩展面 ───────────────────────────────────────────────────────
    app.include_router(skill_router)
    app.include_router(skill_package_router)
    app.include_router(agent_version_router)
    app.include_router(agent_release_router)
    app.include_router(agent_template_router)
    app.include_router(expert_market_router)
    app.include_router(persona_router)
    app.include_router(secret_router)
    app.include_router(memory_router)
    app.include_router(conversation_version_router)

    # ── 治理与配置 ─────────────────────────────────────────────────────────
    app.include_router(governance_router)
    app.include_router(abac_router)
    app.include_router(approval_router)
    app.include_router(approval_flow_router)
    app.include_router(runtime_settings_router)
    app.include_router(preference_router)

    # ── 知识库 ─────────────────────────────────────────────────────────────
    app.include_router(knowledge_router)

    # ── 上传端点：依赖 python-multipart，缺失时只降级该端点 ─────────────────
    include_upload_router(
        app,
        real=knowledge_upload_router,
        unavailable=knowledge_upload_unavailable,
        feature="knowledge_upload",
        label="文件上传",
    )
    include_upload_router(
        app,
        real=skill_package_upload_router,
        unavailable=skill_package_upload_unavailable,
        feature="skill_package_upload",
        label="技能包上传",
    )
    include_upload_router(
        app,
        real=plugin_market_upload_router,
        unavailable=plugin_market_upload_unavailable,
        feature="plugin_market_upload",
        label="插件包上传",
    )
    include_upload_router(
        app,
        real=mcp_market_upload_router,
        unavailable=mcp_market_upload_unavailable,
        feature="mcp_market_upload",
        label="MCP 服务器包上传",
    )
    include_upload_router(
        app,
        real=avatar_upload_router,
        unavailable=avatar_upload_unavailable,
        feature="avatar_upload",
        label="头像上传",
    )

    # ── 个人与运维 ─────────────────────────────────────────────────────────
    app.include_router(avatar_router)
    app.include_router(profile_router)
    app.include_router(usage_router)
    app.include_router(gateway_router)
    app.include_router(git_router)
    app.include_router(search_router)
    app.include_router(model_router)
    app.include_router(model_download_router)
    app.include_router(backup_router)

    # ── 通道与版本 ─────────────────────────────────────────────────────────
    # WebSocket 网关：关闭时（WS_ENABLED=false）端点会直接 close(1008)，
    # 不影响 HTTP 路由。WS 路由不进 OpenAPI。
    app.include_router(ws_router)
    app.include_router(channel_admin_router)
    app.include_router(channel_webhook_router)
    app.include_router(channel_router)
    app.include_router(version_router)

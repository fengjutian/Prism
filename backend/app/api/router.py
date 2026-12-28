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

新增端点放在 `v1/<域>/` 下。已聚合的路由通过域包挂载；
需要单独控制匹配顺序或上传降级的路由在这里注册。
"""

from __future__ import annotations

from fastapi import FastAPI

from app.api.uploads import include_upload_router
from app.api.v1 import agents as v1_agents
from app.api.v1 import conversations as v1_conversations
from app.api.v1 import governance as v1_governance
from app.api.v1 import tools as v1_tools
from app.api.v1.agents.agent_release import router as agent_release_router
from app.api.v1.agents.agent_template import router as agent_template_router
from app.api.v1.agents.agent_version import router as agent_version_router
from app.api.v1.agents.avatar import router as avatar_router
from app.api.v1.agents.avatar_upload import router as avatar_upload_router
from app.api.v1.agents.avatar_upload import unavailable_router as avatar_upload_unavailable
from app.api.v1.agents.expert_intelligence import router as expert_intelligence_router
from app.api.v1.agents.expert_market import router as expert_market_router
from app.api.v1.agents.mcp_gateway import router as agent_mcp_router
from app.api.v1.agents.persona import router as persona_router
from app.api.v1.conversations.conversation_version import router as conversation_version_router
from app.api.v1.conversations.slash import router as slash_router
from app.api.v1.crawler import router as crawler_router
from app.api.v1.execution.cron import router as cron_router
from app.api.v1.execution.evaluations import router as evaluations_router
from app.api.v1.execution.executor_jobs import router as executor_jobs_router
from app.api.v1.execution.git import router as git_router
from app.api.v1.execution.goal_plans import router as goal_plans_router
from app.api.v1.execution.grounding_console import router as grounding_console_router
from app.api.v1.execution.run import router as run_router
from app.api.v1.execution.run_checkpoints import router as run_checkpoints_router
from app.api.v1.execution.terminal import router as terminal_router
from app.api.v1.execution.terminal_sessions import router as terminal_sessions_router
from app.api.v1.execution.workflow_agent_runs import router as workflow_agent_runs_router
from app.api.v1.execution.workflow_cancellations import router as workflow_cancellations_router
from app.api.v1.execution.workflow_definitions import router as workflow_definitions_router
from app.api.v1.execution.workflow_executions import router as workflow_executions_router
from app.api.v1.governance.abac import router as abac_router
from app.api.v1.governance.approval import router as approval_router
from app.api.v1.governance.approval_answer import router as approval_answer_router
from app.api.v1.governance.approval_flow import router as approval_flow_router
from app.api.v1.governance.confidentiality import router as confidentiality_router
from app.api.v1.governance.governance import router as governance_router
from app.api.v1.governance.guardrail_events import router as guardrail_events_router
from app.api.v1.governance.guardrail_snapshots import router as guardrail_snapshots_router
from app.api.v1.governance.guardrail_templates import router as guardrail_templates_router
from app.api.v1.governance.retention import router as retention_router
from app.api.v1.governance.secret import router as secret_router
from app.api.v1.identity.auth import router as auth_router
from app.api.v1.identity.impersonation import router as impersonation_router
from app.api.v1.identity.invitation import router as invitation_router
from app.api.v1.identity.oauth import router as oauth_router
from app.api.v1.identity.preference import router as preference_router
from app.api.v1.identity.profile import router as profile_router
from app.api.v1.identity.team import router as team_router
from app.api.v1.identity.team_sessions import router as team_sessions_router
from app.api.v1.identity.tenant import router as tenant_router
from app.api.v1.identity.user_groups import router as user_groups_router
from app.api.v1.integrations.bot_creator import router as bot_creator_router
from app.api.v1.integrations.bridge import router as bridge_router
from app.api.v1.integrations.bridge_approvals import router as bridge_approvals_router
from app.api.v1.integrations.channel import router as channel_router
from app.api.v1.integrations.channel_admin import router as channel_admin_router
from app.api.v1.integrations.channel_webhook import router as channel_webhook_router
from app.api.v1.integrations.gateway import router as gateway_router
from app.api.v1.integrations.internal_gateway import router as internal_gateway_router
from app.api.v1.integrations.model import router as model_router
from app.api.v1.integrations.model_download import router as model_download_router
from app.api.v1.integrations.onnx_service import router as onnx_service_router
from app.api.v1.integrations.openai_compat import router as openai_compat_router
from app.api.v1.integrations.proactive import router as proactive_router
from app.api.v1.integrations.voice import router as voice_router
from app.api.v1.integrations.ws import router as ws_router
from app.api.v1.knowledge.documents import router as knowledge_documents_router
from app.api.v1.knowledge.documents_chunks import router as documents_chunks_router
from app.api.v1.knowledge.external import router as knowledge_external_router
from app.api.v1.knowledge.folders import router as knowledge_folders_router
from app.api.v1.knowledge.graph import router as knowledge_graph_router
from app.api.v1.knowledge.indexing import router as knowledge_indexing_router
from app.api.v1.knowledge.knowledge import router as knowledge_router
from app.api.v1.knowledge.knowledge_upload import router as knowledge_upload_router
from app.api.v1.knowledge.knowledge_upload import unavailable_router as knowledge_upload_unavailable
from app.api.v1.knowledge.memory import router as memory_router
from app.api.v1.knowledge.memory_candidates import router as memory_candidates_router
from app.api.v1.knowledge.memory_documents import router as memory_documents_router
from app.api.v1.knowledge.memory_mcp import router as memory_mcp_router
from app.api.v1.knowledge.memory_package import router as memory_package_router
from app.api.v1.knowledge.memory_stats import router as memory_stats_router
from app.api.v1.knowledge.memory_tokens import router as memory_tokens_router
from app.api.v1.knowledge.move import router as knowledge_move_router
from app.api.v1.knowledge.search import router as search_router
from app.api.v1.media import router as media_router
from app.api.v1.operations.admin import router as admin_router
from app.api.v1.operations.backup import router as backup_router
from app.api.v1.operations.degradations import router as degradations_router
from app.api.v1.operations.runtime_settings import router as runtime_settings_router
from app.api.v1.operations.setup import router as setup_router
from app.api.v1.operations.usage import router as usage_router
from app.api.v1.operations.version import router as version_router
from app.api.v1.tasks import router as tasks_router
from app.api.v1.tools.mcp_market_upload import router as mcp_market_upload_router
from app.api.v1.tools.mcp_market_upload import unavailable_router as mcp_market_upload_unavailable
from app.api.v1.tools.mcp_servers import router as mcp_router
from app.api.v1.tools.plugin_config import router as plugin_config_router
from app.api.v1.tools.plugin_hooks import router as plugin_hooks_router
from app.api.v1.tools.plugin_market import router as plugin_market_router
from app.api.v1.tools.plugin_market_upload import router as plugin_market_upload_router
from app.api.v1.tools.plugin_market_upload import unavailable_router as plugin_market_upload_unavailable
from app.api.v1.tools.plugin_ui import router as plugin_ui_router
from app.api.v1.tools.skill import router as skill_router
from app.api.v1.tools.skill_package import router as skill_package_router
from app.api.v1.tools.skill_package_upload import router as skill_package_upload_router
from app.api.v1.tools.skill_package_upload import unavailable_router as skill_package_upload_unavailable
from app.api.v1.tools.tool_catalog import router as tool_catalog_router


def register_routers(app: FastAPI) -> None:
    """把所有路由按既定顺序挂到应用上。"""

    # ── 核心资源：Agent / 会话 / 工具 / 治理 ───────────────────────────────
    app.include_router(v1_agents.router)
    app.include_router(v1_conversations.router)

    # 插件市场必须排在 tools **前面**：否则 /tools/plugins/market 会被
    # /tools/{tool_id} 抢先接走。同理 MCP 服务器管理必须先于 tools 的
    # /mcp/servers/{server_name}/sync。
    app.include_router(plugin_market_router)
    app.include_router(plugin_config_router)
    app.include_router(plugin_hooks_router)
    app.include_router(plugin_ui_router)
    app.include_router(mcp_router)

    app.include_router(v1_tools.router)
    app.include_router(v1_governance.router)
    app.include_router(tool_catalog_router)

    # ── 身份与组织 ─────────────────────────────────────────────────────────
    app.include_router(auth_router)
    # 首启向导：这两个端点**免认证**（首启时系统里还没有凭据），
    # 鉴权由端点自己严格条件化（见 api/v1/operations/setup.py 的模块说明）。
    app.include_router(setup_router)
    app.include_router(team_router)
    # 团队会话端点紧跟团队本体：拆分前它们就在同一个模块里，顺序不能变。
    app.include_router(team_sessions_router)
    app.include_router(user_groups_router)
    app.include_router(invitation_router)
    app.include_router(impersonation_router)
    app.include_router(tenant_router)
    app.include_router(oauth_router)
    app.include_router(admin_router)

    # ── 执行与编排 ─────────────────────────────────────────────────────────
    # 文件检查点端点在 run 之前注册：拆分前它们就是 run 模块里的头几个路由。
    app.include_router(run_checkpoints_router)
    # 人工复核控制台（/grounding/*）原先挂在 run 路由内部，注册顺序同拆分前。
    app.include_router(grounding_console_router)
    app.include_router(run_router)
    # 目标计划与跨会话交接：计划表是交接的锚点，紧跟运行端点注册。
    app.include_router(goal_plans_router)
    app.include_router(workflow_agent_runs_router)
    app.include_router(workflow_definitions_router)
    app.include_router(workflow_executions_router)
    # 取消记录 / outbox 端点紧跟执行端点：拆分前它们就在同一个模块里，顺序不能变。
    app.include_router(workflow_cancellations_router)
    app.include_router(cron_router)
    app.include_router(evaluations_router)
    app.include_router(executor_jobs_router)
    app.include_router(slash_router)
    app.include_router(terminal_router)
    app.include_router(terminal_sessions_router)

    # ── Agent 扩展面 ───────────────────────────────────────────────────────
    app.include_router(skill_router)
    app.include_router(skill_package_router)
    app.include_router(agent_version_router)
    app.include_router(agent_release_router)
    app.include_router(agent_template_router)
    app.include_router(expert_intelligence_router)
    app.include_router(expert_market_router)
    app.include_router(persona_router)
    app.include_router(secret_router)
    # 候选路由先注册：/memories/candidates 不能被 /memories/{memory_id} 抢走
    app.include_router(memory_candidates_router)
    app.include_router(memory_documents_router)
    app.include_router(memory_tokens_router)
    app.include_router(memory_stats_router)
    app.include_router(memory_package_router)
    app.include_router(memory_mcp_router)
    app.include_router(memory_router)
    app.include_router(agent_mcp_router)
    app.include_router(conversation_version_router)

    # ── 治理与配置 ─────────────────────────────────────────────────────────
    app.include_router(governance_router)
    app.include_router(guardrail_snapshots_router)
    app.include_router(guardrail_templates_router)
    app.include_router(guardrail_events_router)
    app.include_router(abac_router)
    app.include_router(approval_router)
    app.include_router(approval_answer_router)
    app.include_router(approval_flow_router)
    app.include_router(runtime_settings_router)
    app.include_router(confidentiality_router)
    app.include_router(retention_router)
    app.include_router(preference_router)

    # ── 知识库 ─────────────────────────────────────────────────────────────
    app.include_router(knowledge_router)
    app.include_router(knowledge_documents_router)
    app.include_router(documents_chunks_router)
    app.include_router(knowledge_folders_router)
    app.include_router(knowledge_external_router)
    app.include_router(knowledge_move_router)
    app.include_router(knowledge_graph_router)
    app.include_router(knowledge_indexing_router)
    app.include_router(media_router)
    app.include_router(tasks_router)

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
    app.include_router(crawler_router)
    app.include_router(model_router)
    app.include_router(model_download_router)
    app.include_router(onnx_service_router)
    app.include_router(voice_router)
    app.include_router(backup_router)

    # ── 通道与版本 ─────────────────────────────────────────────────────────
    # WebSocket 网关：关闭时（WS_ENABLED=false）端点会直接 close(1008)，
    # 不影响 HTTP 路由。WS 路由不进 OpenAPI。
    app.include_router(ws_router)
    # 实例互联：管理面走 HTTP，隧道面是 WS（不进 OpenAPI）；关闭时端点一律拒绝。
    app.include_router(bridge_router)
    app.include_router(bridge_approvals_router)
    app.include_router(channel_admin_router)
    app.include_router(bot_creator_router)
    app.include_router(channel_webhook_router)
    app.include_router(channel_router)
    app.include_router(proactive_router)
    # L2 独立网关进程：服务签名鉴权，不进 OpenAPI，默认（无服务凭据）返回 404。
    app.include_router(internal_gateway_router)
    # P4 入站 OpenAI 兼容层：默认关闭，路由本身也不进 OpenAPI。
    app.include_router(openai_compat_router)
    app.include_router(version_router)
    # 降级登记表：只读快照，与版本信息同属「部署自述」，不需要租户上下文
    app.include_router(degradations_router)

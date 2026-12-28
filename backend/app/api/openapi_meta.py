"""OpenAPI documentation metadata for the Prism API."""

from __future__ import annotations

from fastapi import FastAPI

OPENAPI_DESCRIPTION = (
    "Prism 平台 API。所有 `/api/v1` 业务端点都需要 API Key 或登录会话；"
    "写操作按权限与租户边界校验，分页接口返回统一分页信封，错误返回 `ErrorEnvelope`。"
    "本地模型、ONNX 推理、知识图谱和生成式媒体等能力按配置开关启用。"
)

TAG_DESCRIPTIONS: dict[str, str] = {
    "abac": "基于属性的访问控制规则与资源授权。",
    "admin": "平台管理员：用户、租户、模型目录与系统设置。",
    "agent-mcp": "Agent 级 MCP 网关与工具暴露。",
    "agent-releases": "Agent 发布快照与版本发布。",
    "agent-templates": "专家模板库、模板元数据与一键创建。",
    "agent-versions": "Agent 配置版本、对比与回滚。",
    "approval-flows": "审批流程定义与审批链路配置。",
    "approvals": "人工确认、待办审批与审批结果。",
    "auth": "登录、会话、API Key 与认证信息。",
    "auth-ext": "OIDC、LDAP 等外部身份提供商登录。",
    "avatars": "Agent 头像上传、读取与回退。",
    "backup": "备份导出、导入、调度与恢复。",
    "bridge": "实例互联 Bridge、限流、心跳与远程审批。",
    "channels": "IM 渠道接入、绑定与管理。",
    "confidentiality": "数据分级、敏感度策略与导出限制。",
    "connectors": "外部连接器、凭据、OAuth 与执行期解析。",
    "conversation-versions": "会话历史版本、快照与恢复。",
    "crawler": "网页爬虫任务、抓取结果与归档。",
    "cron": "定时任务、触发与运行记录。",
    "egress": "动态出口命令规则：按工具名放行沙箱执行器的网络命令。",
    "executor-jobs": "提交、查询、等待和取消沙箱执行任务。",
    "evaluations": "评测套件、评测任务、阈值判定与结果查询。",
    "expert-intelligence": "专家智能推荐与使用分析。",
    "expert-market": "专家市场发布、安装与卸载。",
    "gateway": "网关运行状态、健康检查与管理。",
    "git": "代码仓库、提交与工作区操作。",
    "goal-plans": "目标计划：阶段进度查询与跨会话交接。",
    "governance": "治理策略、审计、数据保留与运行时配置。",
    "impersonation": "平台管理员代登录与身份切换。",
    "internal": "内部服务调用；默认不进入 OpenAPI。",
    "invitations": "成员邀请、接受邀请与角色分配。",
    "knowledge": "知识库、文档、检索、原件与知识图谱。",
    "mcp": "MCP 服务器、传输配置与市场安装。",
    "media": "生成式媒体：图片、视频生成与任务状态。",
    "memory": "长期记忆、归档与向量召回。",
    "model-downloads": "Ollama/ONNX 本地模型下载任务与目录。",
    "models": "模型提供商、模型路由与能力配置。",
    "onnx": "本地 ONNX 嵌入模型状态与独立推理。",
    "openai-compatible": "OpenAI 兼容入站接口；默认关闭。",
    "operations": "运维自检、降级登记与系统诊断。",
    "personas": "人设档案、MBTI 测评与运行时切换。",
    "preferences": "用户界面与行为偏好。",
    "profile": "当前用户资料、会话与密码。",
    "proactive": "主动决策策略、事件、执行与效果反馈。",
    "retention": "数据保留策略与清理记录。",
    "runs": "Agent 运行、事件流、引用与结果。",
    "runtime-settings": "运行时配置的读取与更新。",
    "search": "全局搜索与聚合检索。",
    "secrets": "密钥与凭据引用管理。",
    "setup": "首次初始化与引导状态。",
    "skill-packages": "技能包上传、安装与版本管理。",
    "skills": "技能清单、启用与执行。",
    "slash": "斜杠命令目录与执行。",
    "tasks": "任务模板、任务预算与预算消耗。",
    "teams": "团队协作、成员与任务分发。",
    "tenants": "租户、成员、角色与组织边界。",
    "terminal": "受控终端会话与命令执行。",
    "text-assist": "文本润色、摘要与辅助生成。",
    "tool-catalogs": "工具目录、场景包与 Agent 应用。",
    "tools": "工具定义、插件、策略与调用记录。",
    "usage": "用量、成本与报表。",
    "user-groups": "用户组、成员与共享授权。",
    "version": "版本信息与更新检查。",
    "voice": "语音转写（STT）与语音合成（TTS）。",
    "workflows": "工作流定义、执行与 Agent 节点。",
    "ws": "WebSocket 网关与事件推送。",
}


def _fallback_summary(operation_id: str) -> str:
    base = operation_id.split("_api_", 1)[0].strip("_")
    words = base.replace("_", " ").strip()
    if not words:
        return operation_id or "API operation"
    return words[0].upper() + words[1:]


def install_openapi_metadata(app: FastAPI) -> None:
    """Attach tag descriptions and ensure every operation has a summary.

    Many routers already carry explicit summaries; this fills the remaining
    function-name-derived operations without needing to touch every decorator.
    """
    app.openapi_tags = [
        {"name": name, "description": description} for name, description in TAG_DESCRIPTIONS.items()
    ]
    app.description = OPENAPI_DESCRIPTION
    original_openapi = app.openapi

    def custom_openapi():
        schema = original_openapi()
        for methods in schema.get("paths", {}).values():
            for operation in methods.values():
                if not isinstance(operation, dict):
                    continue
                if not operation.get("summary"):
                    operation["summary"] = _fallback_summary(str(operation.get("operationId") or ""))
        app.openapi_schema = schema
        return schema

    app.openapi = custom_openapi  # type: ignore[method-assign]

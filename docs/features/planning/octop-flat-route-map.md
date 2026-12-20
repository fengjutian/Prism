# Octop 扁平路由对照

Octop 把 99 个路由文件平铺在 `api/routers/`；本项目的路由按资源域组织在 `api/v1/` 下。
两者没有按文件名一一对应，下面按能力做映射。结论：**能力由资源化路由覆盖，不复制扁平文件布局**；
真正缺少的能力另列为独立缺口，而不是靠增加空壳路由补数。

| Octop 路由族 | 本项目对应 | 状态 |
|---|---|---|
| `agents`、`agent_tools`、`agent_mcp`、`subagents` | `api/v1/agents/`、`tools/`、`mcp_gateway`、子代理工具 | 已覆盖 |
| `agent_files`、`filesystem`、`workspace`、`workspace_git` | `api/v1/tools/workspace.py`、`execution/git.py`、`terminal.py` | 已覆盖（受控工作区，不是任意主机文件系统） |
| `file_checkpoints` | `api/v1/execution/run_checkpoints.py` 的 run file checkpoints | 已覆盖 |
| `app_config`、`envs`、`settings` | `api/v1/governance/runtime_settings`、`core/config.py` | 已覆盖（配置走运行时设置，不暴露任意环境变量） |
| `security`、`decision`、`observability` | `governance/abac.py`、`confidentiality.py`、`approval.py`、`operations/` | 已覆盖 |
| `users`、`user_roles`、`user_groups`、`invites` | `identity/tenant.py`、`invitation.py`、`user_groups.py`、`team.py` | 已覆盖 |
| `auth*`、`codex_memory_review` | `identity/auth.py`、`oauth.py`、`memory` | 认证已覆盖；Codex OAuth 仍是独立缺口 |
| `channels`、`bot_creators` | `integrations/channel*.py`、`bot_creator.py` | 渠道已覆盖；创建器后端已覆盖，缺前端向导 |
| `media_generation` | `media` 工具（image/video/audio） | 已覆盖 |
| `voice` | `api/v1/integrations/voice.py`、`services/voice.py` | 基础 STT/TTS 已覆盖；实时/Provider 管理/前端录音未做 |
| `memory*` | `memory` 模块与工具 | 已覆盖 |
| `connectors`、`providers`、`ollama*`、`onnx*` | `connectors`、`models`、`model-downloads`、`onnx` | 已覆盖 |
| `skills`、`skill_packages`、`slash`、`preferences`、`text_assist` | 对应资源路由 | 已覆盖 |
| `backup`、`bridge`、`cron`、`usage`、`version`、`setup`、`health` | 对应资源路由 | 已覆盖 |
| `i18n` | 前端偏好 + 服务端语言规则 | 能力已覆盖；没有按 Octop 形状提供任意 bundle 下载 |
| `uploads` | 聊天附件原件 + 知识库原件 | 已覆盖（会话/知识库作用域，不是全局上传目录） |
| `themes`、`tls`、`update_store`、`cloud`、`managed`、`acp`、`proactive_care` | 无等价资源路由 | 未做：主题/证书/更新中心/云实例/托管 ACP/主动关怀 |

这份对照只说明路由组织差异；能力判断以 [octop-feature-inventory.md](octop-feature-inventory.md) 为准。

# 功能文档索引

本目录存放**功能级**文档：设计稿、对标清单、实现说明。总体架构与接口契约在上一层
（`architecture.md` / `api-contract.md` / `data-model.md` / `security.md`）。

## 状态一览

| 功能 | 状态 | 文档 | 提交 |
|---|---|---|---|
| 会话模式 Ask / Plan / Craft | ✅ 已实现 | [conversation-modes.md](conversation-modes.md) | `68287ff` |
| 定时任务 cron | ✅ 已实现 | [cron.md](cron.md) | `b99d2b2` |
| 人工审批 HITL | ✅ 已实现 | [hitl.md](hitl.md) | `e5bf6e3` |
| 上下文压缩（历史摘要） | ✅ 已实现 | [context-summary.md](context-summary.md) | `072c456` |
| 长期记忆 | ✅ 已实现 | [long-term-memory.md](long-term-memory.md) | `0156a28` |
| 子代理 | ✅ 已实现 | [subagents.md](subagents.md) | `3d4cd95` |
| 知识库 RAG | ✅ 已实现 | [knowledge-base.md](knowledge-base.md) | `1c6ad7c` + `981d1f8`（前端界面） |
| 用量报表 | ✅ 已实现 | [usage-report.md](usage-report.md) | `6da4f8a` |
| 工具结果大 payload 旁路 | ✅ 已实现 | [tool-result-offload.md](tool-result-offload.md) | `f078685` + `b0788b2` |
| 执行器输入文件挂载 | ✅ 已实现 | [executor-input-mounts.md](executor-input-mounts.md) | `2b21efb` + `8869264` |
| 产物中心 | ✅ 已实现 | [artifact-center.md](artifact-center.md) | `a05a5bf` |
| 备份与恢复 | ✅ 已实现 | [backup.md](backup.md) | `ebe05ea` |
| 会话分叉 fork | ✅ 已实现 | [conversation-fork.md](conversation-fork.md) | `8aa6553` |
| 通用 webhook 通道 | ✅ 已实现 | [webhook-channel.md](webhook-channel.md) | 本次提交 |
| 本地模型（Ollama） | ✅ 已实现 | [local-model-ollama.md](local-model-ollama.md) | 本次提交 |
| 插件化工具协议 | ✅ 已实现 | [plugin-protocol.md](plugin-protocol.md) | `ebeba18` |
| 本地技能导入与管理 | ✅ 已实现 | [local-skill-import.md](local-skill-import.md) | 本次提交 |
| Agent 配置版本与回滚 | ✅ 已实现 | [agent-versions.md](agent-versions.md) | 合并 `f8efd96` 后回填 |
| 审计视图（筛选 / 链校验） | ✅ 已实现 | [audit-view.md](audit-view.md) | 合并 `f8efd96` 后回填 |
| 斜杠命令（服务端命令目录） | ✅ 已实现 | [slash-commands.md](slash-commands.md) | 合并 `f8efd96` 后回填 |
| Octop 功能全景（对齐基线） | 📚 参考 | [octop-feature-inventory.md](octop-feature-inventory.md) | `414db2d` |

## 已实现能力（本仓）

按能力域列出，便于回答「这个项目现在能做什么」：

| 域 | 能力 | 关键位置 |
|---|---|---|
| 对话 | 会话/消息、会话模式三档 | `api/routes.py`、`services/conversation_modes.py` |
| Agent | CRUD、技能绑定 | `api/routes.py`、`services/skills.py` |
| Agent 配置版本 | 保存后自动存版、手动里程碑、回滚（只改快照字段） | `services/agent_versions.py`、`api/agent_version_routes.py`、`frontend/src/features/agents/AgentEditor.tsx` |
| 工具治理 | 注册 → JSON Schema → policy → 审计 → 执行；内建白名单 | `services/tooling/tool_gateway.py`、`tool_executor.py` |
| 大 payload 旁路 | 结果剥离 + `artifact.read` 取回，模型上下文不被撑爆 | `services/tooling/tool_offload.py`、`agent_runtime.py` |
| 隔离执行器 | Docker 沙箱、产物收集、只读输入挂载（仅本租户产物）、产物中心界面 | `services/tooling/tool_executor.py`、`services/artifacts.py`、`rust-executor/src/docker.rs`、`frontend/src/features/artifact-center/ArtifactPanel.tsx` |
| MCP | stdio 客户端、连接池、串行化、空闲回收 | `services/mcp_client.py`、`mcp_pool.py` |
| 运行 | 运行记录、事件流、SSE、断线续传 | `api/run_routes.py`、`services/run_stream.py` |
| 定时任务 | cron 表达式、进程内调度、执行记录 | `services/cron.py`、`cron_scheduler.py`、`api/cron_routes.py` |
| 人工审批 | 工具挂起、批准/拒绝、检查点续跑 | `services/approvals.py`、`tool_gateway.py`、`api/approval_routes.py` |
| 上下文压缩 | 历史摘要替代整条丢弃、增量摘要 | `services/summarizer.py`、`agent_runtime.py`、`context.py` |
| 长期记忆 | 词法召回、按需注入、会话提炼 | `services/memory.py`、`api/memory_routes.py` |
| 子代理 | 派生完整子运行、深度上限、结果回灌 | `services/subagents.py`、`tool_gateway.py` |
| 知识库 | 切块、向量化、词面门控检索、工具接入、前端界面 | `services/knowledge_base/knowledge.py`、`embeddings.py`、`api/knowledge_routes.py`、`frontend/src/features/knowledge/KnowledgePanel.tsx` |
| 用量报表 | 总量、时间序列、维度分解、前端界面 | `services/usage_reporting/usage.py`、`api/usage_routes.py` |
| 备份与恢复 | 导出/导入租户数据（merge、重算排期） | `services/backup.py`、`api/backup_routes.py` |
| 会话分叉 | 整段/按消息复制分支、摘要边界 | `services/conversation_fork.py` |
| webhook 通道 | 入站消息、外部用户↔会话绑定 | `services/channels.py`、`api/channel_routes.py` |
| 本地模型 | Ollama NDJSON 流与工具调用 | `services/model_providers/ollama_provider.py` |
| 插件协议 | 插件目录发现、子进程执行、租户级注册、治理链复用 | `services/plugins.py`、`api/tool_routes.py`、`frontend/src/features/tools/ToolsPanel.tsx` |
| 认证 | API Key、OIDC/JWT、三角色 RBAC | `services/api_keys.py`、`core/security.py` |
| 多租户 | 数据层强制隔离、组织与成员、成员覆盖 IdP 角色 | `db/tenancy.py`、`services/tenants.py` |
| 限流 | 每分钟限流、日配额（内存 / Redis） | `services/rate_limit.py` |
| 审计 | 只追加 + 哈希链 | `services/audit_chain.py` |
| 审计视图 | 前缀筛选（通配符转义）、动作清单、哈希链校验 | `services/audit.py`、`api/tool_routes.py`、`frontend/src/features/tools/ToolsPanel.tsx` |
| 斜杠命令 | 服务端命令目录 + 只读命令执行 | `services/slash.py`、`api/slash_routes.py` |
| 可观测 | OpenTelemetry trace/metrics/log 关联 | `core/telemetry.py` |
| 评测 | 评测 runner 与套件 | `evals/` |
| 前端 | 十视图、模式切换、窄屏适配 | `frontend/src/` |

## 待办（按不依赖外部服务优先）

| 批次 | 功能 | 依赖 | 状态 |
|---|---|---|---|
| B4 | 平台超管与计费（跨租户管理员视图、token/金额口径、`CostRecord`） | 模型价格表 | 未开始 |
| B5 | 用量报表补 token 与金额口径（xlsx 导出已落地） | 模型价格表 | 未开始 |
| B6 | 知识库 OCR（扫描版 PDF）、索引任务队列 | OCR 引擎 | 未开始 |
| V0.4 | Temporal（持久化工作流调度） | Temporal 服务 | 未开始 |
| V1.0 | Agent Studio、React Flow Workflow Editor | 无 | 未开始 |
| V1.0 | Agent 发布（灰度/回滚到发布点）、`Checkpoint`、`Secret` | 无 | 未开始 |
| V1.0 | 多 Agent 协作（团队、任务分发） | 无 | 未开始 |
| V1.0 | SDK / CLI、Webhook、私有化部署 | 无 | 未开始 |

完整差距清单见 [octop-feature-inventory.md](octop-feature-inventory.md)。

## 写新功能文档的约定

1. 文件名用 kebab-case，与功能同名；
2. 开头写明**对标对象**与**状态**（设计稿 / 已实现）；
3. 必须有「问题 → 根因 → 方案 → 边界」四段，避免只写"怎么做"而不写"为什么"；
4. 引用代码时写 `file:line`，并在实现后回来核对行号；
5. 明确列出「不做什么」，比列出"要做什么"更能防止范围膨胀；
6. 实现完成后把状态改为「已实现」，并把提交号填进上表。

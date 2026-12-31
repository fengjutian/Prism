# Octop 功能全景与对齐基线

> 参考对象：**仓内 `Octop/`（v1.0.3b9 / 1fad0751）**——随仓库发布，可被脚本直接实测；
> 更早的基线是 `D:\GitHub\HomeMind\src\octop`（v1.0.2b6），两者数字不可混用。
> 用途：作为「功能对齐」的基线清单——先看清对方有什么，再决定做什么。
> 状态标记：✅ 已有且经过测试 ｜ 🟡 部分具备 ｜ ❌ 没有
> 数字可用 `python scripts/count_inventory.py` 复核：§0 / §0.1 的指标块由该脚本按目录实测生成
> （`--write` 重写），`--strict` 在任一指标块过期或 §15 与实际不符时返回 1，已进 CI。

## 0. 规模对照（先说清量级）

<!-- inventory-metrics:start -->
| 维度 | Octop（v1.0.3 / ba107b30） | 本项目 |
|---|---|---|
| 后端 Python 文件 | 804 | 701 |
| 后端代码行 | 218,934 | 146,337 |
| API 端点 | 722（103 个路由文件） | 583（149 个文件、98 个 router） |
| 前端 | dashboard（React）+ desktop + mobile | 543 个 ts/tsx、162,155 行、34 个视图 |
| 内建工具 | 主仓 6 个插件目录（26 个内置插件已移出主仓） | 65 个（artifact.list / artifact.read / browser.capture_layout / browser.capture_state / browser.click / browser.dom_tree / browser.eval_js / browser.explain_click / browser.fill / browser.go_back / browser.go_forward / browser.hover / browser.inspect_assets / browser.navigate / browser.network_summary / browser.press / browser.reload / browser.screenshot / browser.scroll / browser.select / browser.set_viewport / browser.type / browser.wait / browser.wait_for_stable / code_mode.run / computer.analyze / computer.authorize / computer.click / computer.key / computer.list_windows / computer.revoke / computer.screenshot / computer.type / current_time / desktop.backend_status / echo / knowledge_search / local_directory.create / local_directory.download / local_directory.edit / local_directory.glob / local_directory.grep / local_directory.list / local_directory.mkdir / local_directory.modify / local_directory.move / local_directory.read_document / local_directory.stat / office.exec / spawn_subagent / spawn_subagents / workspace.check_links / workspace.export_zip / skill.* 5 个 / git.* 7 个） |
| 测试 | 721 个测试文件、6,537 个用例函数、163,695 行（`Octop/tests/`，不计入上面的后端行数） | 409 个测试文件、4,241 个用例函数（参数化展开前）+ 97 条 Rust 单测 |

**结论先行**：后端代码是对方的 67%（218,934 vs 146,337 行，差 1.5 倍），API 端点 81%（722 vs 583），用例数 65%（6,537 vs 4,241）。
差距**不在产品内容**（旧口径「44% 是内容与生态」已随 v1.0.3b9 失效，见 §0.1），而在 Agent 运行时的广度、API 面与测试厚度——这三样只能逐条补，不能靠搬运。
<!-- inventory-metrics:end -->

### 0.1 那几倍差距的构成

差距的**构成**比差距的**大小**更说明问题，而构成会随对标版本变——这里踩过一次坑：

基线从 v1.0.2b6 换到 **v1.0.3b9** 之后，旧结论「接近一半（44%）是内容与生态」**不成立了**。
新版本把 26 个内置插件搬出主仓（`infra/agents/plugins/bundled/` 里只剩一个 `__init__.py`，改成仓根
`plugins/` 下的 6 个 demo 插件），专家目录也从 94 个文件缩到 12 个（内容转由 `market/` 承接）。
拿旧分母去看，会把「内核差得多」误读成「内容差得多」，进而得出「照抄没意义、所以不用追」的错误结论。

下表由 `scripts/count_inventory.py` 按目录实测生成，随 `--write` 刷新：

<!-- inventory-composition:start -->
| 分组 | Python 行 | 占比 | 包含 |
|---|---|---|---|
| 接入与端 | 55,483 | 25.3% | IM 渠道 / 实例互联 / 连接器 / 语音 / 主动关怀 / CLI / 部署 / 插件与桌面端 |
| 内容与运营 | 7,292 | 3.3% | 专家与市场元数据、多语言文案——随产品运营增删，不是平台能力 |
| 内核（其余） | 156,822 | 71.4% | Agent 运行时、工具治理、知识库、记忆、认证、备份、API 面 |
| **合计** | **219,597** | 100% | `src/octop` + 仓根 `plugins/`、`desktop/` 的 Python |
<!-- inventory-composition:end -->

口径：只数 `.py`，不含 `__pycache__`；`Octop/tests/` 单独统计在 §0，不计入这里。
「接入与端」是要接外部系统或另起一个端才成立的部分，「内容与运营」是随产品运营增删的元数据与文案，
剩下的才是 Agent 运行时与治理本身。

> 合计比 §0 的后端行数略多，因为本表把仓根 `plugins/`、`desktop/` 的 Python 也算了进来（它们不在 `src/octop` 里）。

所以对策要分开：**内核那部分只能靠 §1–§14 的清单逐条追**；内容那部分不该照抄，它是别人家的产品内容库。
倍数与占比一律由脚本算出，正文不手写数字。

### 0.2 几个「它没有、我们净增」的维度

全量递归扫描 Octop **757 个** Python 文件（v1.0.3b9）得到的硬结论，2026-12 复核仍成立：


| 能力 | 本项目 | Octop | 说明 |
|---|---|---|---|
| 审计哈希链（`prev_hash` / `entry_hash`） | 有 | **0 处命中** | Octop 的审计日志是普通追加，没有防篡改链 |
| ORM 级租户过滤（`with_loader_criteria`） | 有 | **0 处命中** | 见下 |
| 组织隔离字段（`workspace_id` / `organization_id` / `org_id`） | 有 | **0 处命中** | Octop 全仓没有组织边界 |
| OpenTelemetry | 有 | 6 处命中 | Octop 基本没有链路追踪 |
| 容器沙箱执行后端 | Rust + Docker 自研 | 70 处命中 | Octop 只是按需安装 `opensandbox` SDK 的薄适配层（`infra/backend/opensandbox_deps.py`），没有资源限制、只读根、禁网、产物收集与校验 |
| AI 网关（多上游路由 / 熔断 / 硬配额） | 有 | **0 处命中** | Octop 的多 provider 是**并列的适配器**，没有「按逻辑模型选上游、失败兜底、事前占额度」这一层 |

**Octop 里的 `tenant_id` 不是租户。** `infra/gateway/gateway.py:112` 的注释原文是
「by `InboundMessage.tenant_id` (== agent ULID)」——它把 agent 本身叫作 tenant，
用于消息路由归组。全仓 41 处 `tenant` 命中里，没有一处是组织隔离。

→ 我们的多租户不是「和它对齐」的项目，是**它根本没有的维度**。


---

## 1. 对话与线程

| 能力 | Octop 位置 | 本项目 |
|---|---|---|
| 多轮会话、消息持久化 | `infra/history`（17 文件）、`api/routers/agents` | ✅ |
| 会话模式 Ask / Plan / Craft | `infra/agents/conversation_mode.py` | ✅（见 [conversation-modes.md](../conversations/conversation-modes.md)） |
| 线程版本化历史、轨迹事件 | `infra/history`（"legacy data is never migrated on read"） | ✅ [会话历史版本化](../conversations/conversation-versions.md)：自动存版 / 手动存版 / 按快照恢复（默认保留 20 版） |
| 线程分叉 fork | `infra/agents/threads/fork.py` | ✅（见 [conversation-fork.md](../conversations/conversation-fork.md)） |
| 上下文占用分解 | `infra/agents/threads/context_breakdown.py` | ✅ 字符分项 + **token 侧估算分项**（`*_tokens` + `token_estimated` / `token_source` 标明来源，开关 `CONTEXT_TOKEN_BREAKDOWN_ENABLED` 默认关，关着时 payload 逐字节不变），见 [context-token-breakdown.md](../conversations/context-token-breakdown.md) |
| 历史摘要 / 压缩 | harness memory+slim（`infra/agents/memory/slim*.py`） | ✅（见 [context-summary.md](../conversations/context-summary.md)） |
| 大 payload 旁路（artifact） | `middleware/octop_ui_offload.py` | ✅（见 [tool-result-offload.md](../tools/tool-result-offload.md)） |

## 2. Agent 运行时

| 能力 | Octop 位置 | 本项目 |
|---|---|---|
| Agent 定义 / 增删改查 | `infra/agents/manager.py`、`api/routers/agents` | ✅ |
| 专家（experts）目录、市场发布、默认 Agent | `infra/agents/experts`（12 文件：catalog / publish / avatar…；v1.0.2b6 时是 94 文件） | ✅ 角色**内容库**（293 个内置角色 + 一键创建，其中 22 个是从 Octop 搬来的默认专家）、**专家包机制**（manifest 元数据：欢迎语 / 快捷提示 / 任务范例；捆绑 skills/ 与 agents/；默认 Agent）、**头像**（PNG/JPEG/WebP，存储后端 + 回退 emoji）与**市场发布**（签名 JSON 包 + 安装记录：发布 / 列表 / 详情 / 安装 / 卸载，包内无可执行代码）都已落地，见 [agent-templates.md](../agents/agent-templates.md)、[agent-avatars.md](../agents/agent-avatars.md)、[expert-market.md](../agents/expert-market.md) |
| 人设 persona + MBTI 档案 | `infra/agents/persona`、`api/routers/mbti` | ✅ 16 型档案 + 人设渲染 + 按人设创建 Agent + 28 题测评 + **运行时切换**（人设是叠加层，见 [persona-runtime-switch.md](../agents/persona-runtime-switch.md)） |
| 子代理 subagents | `infra/agents/subagents/catalog.py`、`api/routers/subagents` | ✅（见 [subagents.md](../agents/subagents.md)） |
| 团队协作（host/member、任务分发） | `infra/agents/teams`（team_manager / jobs / welcome） | ✅（见 [team-collaboration.md](../agents/team-collaboration.md)） |
| 运行上限 / 运行时参数 | `infra/agents/settings/runtime_limits.py` | ✅ `max_tool_iterations`、运行 token 预算 `MAX_TOKENS_PER_RUN`，以及**单次运行时长上限** `MAX_RUN_SECONDS` / **工具调用次数上限** `MAX_TOOL_CALLS_PER_RUN`（都进运行时配置白名单；触发时记 `run.limit_reached`，见 [agent-harness.md](../agents/agent-harness.md) §6） |
| 工具目录与默认开关 | `infra/agents/settings/tool_catalog.py` | ✅ registry + **工具目录 catalog**（按场景打包、应用到 Agent，见 [tool-catalog.md](../tools/tool-catalog.md)） |

## 3. 工具、插件与治理

| 能力 | Octop 位置 | 本项目 |
|---|---|---|
| 工具注册 + JSON Schema 校验 | `infra/agents/plugins`、`api/routers/agent_tools` | ✅ |
| 服务端策略（deny-by-default）+ 审计 | `infra/agents/security/policy_store.py`、`tool_guard_rules.py` | ✅ |
| 插件系统 + 插件市场 + 插件 UI 渲染宿主 | `infra/agents/plugins`（8 文件）、仓根 `plugins/`（6 个 demo 插件，原 `bundled/` 26 个已移出主仓）、dashboard `toolRenderers` | ✅ 协议 + 市场（本地目录 + 平台超管安装）+ 白名单渲染宿主，见 [plugin-protocol.md](../tools/plugin-protocol.md) |
| Octop UI 渲染协议（`octop_ui.renderer`） | 原 26 个内置插件（v1.0.3b9 已移出主仓） | ✅ 兼容层已做：工具结果里的 `octop_ui.renderer` 可驱动插件渲染器，`data` 解包后交给渲染器；后端/前端测试覆盖 |
| MCP 客户端 | `api/routers/internal_mcp`、`infra/connectors` MCP builders | ✅（stdio + streamable-http，连接池） |
| MCP 服务器管理 / 市场 | `infra/connectors`（45 文件：catalog、credential、oauth） | ✅ 服务器清单（环境变量 + 已安装取并集）+ 本地目录市场 + **zip 包上传** + 安装/卸载（平台超管）+ **stdio / streamable-http 双传输** + 子进程环境隔离 + 连接池配置指纹，见 [mcp-servers.md](../tools/mcp-servers.md) |
| 隔离执行器（Docker） | 本项目 `rust-executor`（对标物在 Octop 是 workspace/terminal） | ✅（见 [executor-input-mounts.md](../execution/executor-input-mounts.md)、[executor-network-allowlist.md](../execution/executor-network-allowlist.md)、[executor-streaming-logs.md](../execution/executor-streaming-logs.md)、[executor-sandbox-backends.md](../execution/executor-sandbox-backends.md)） |
| HITL 人工审批 | `infra/gateway/hitl`（store / coordinator / format）、`agents/security/hitl_session` | ✅（见 [hitl.md](../workflows/hitl.md)） |
| Git 仓库操作（状态 / 差异 / 提交 / 暂存） | `infra/git`（target / repo / binary） | ✅（见 [git-integration.md](../tools/git-integration.md)；范围由 `git_repository_roots` 划定，留空不开放；不做 push / merge） |
| 二进制读取守卫、图片工作区中间件 | `middleware/binary_read_guard.py`、`workspace_image.py` | ✅ 字节入口守卫（魔数 + NUL 启发式；文本路径逐字节不变）+ **执行器 stdout/stderr 守卫（严格 UTF-8 校验 + 协议二进制标记位）** + 产物图片回灌给视觉模型，见 [binary-guard.md](../execution/binary-guard.md) |

## 4. 技能

| 能力 | Octop 位置 | 本项目 |
|---|---|---|
| 技能定义与绑定 Agent | `api/routers/skills`、`infra/skills` | ✅（简版：Skill 表 + skill_names） |
| 技能包 / 安装 / 卸载 | `infra/skills/install.py`、`skill_packages*.py` | ✅ [技能包（整包资源）安装与卸载 + SkillHub 市场](../tools/skill-packages.md) |
| SkillHub 市场（搜索、安装、上传） | `skillhub_market.py`、`skillhub_common.py`、`api/routers/skill_packages` | ✅ 见 [skill-packages.md](../tools/skill-packages.md) |
| 演示文稿等成品技能 | `infra/agents/builtin_skills/office-documents` | ✅（见 [office-documents-skill.md](../tools/office-documents-skill.md)；`infra/skills/presentation.py` 只是目录展示元数据，不是成品技能） |
| 技能管理技能（skill-manager） | `infra/agents/builtin_skills/skill-manager` | ✅（见 [skill-manager.md](../tools/skill-manager.md)；默认停用，需显式启用并放行） |

## 5. 知识库（RAG 全链路）

| 能力 | Octop 位置 | 本项目 |
|---|---|---|
| 知识库 CRUD | `infra/knowledge/service.py`、`api/routers/knowledge_bases` | ✅ |
| 解析 / OCR / 分块 | `parse.py`、`ocr.py`、`chunk.py` | ✅ 文本解析与切块 + 扫描件 OCR（本地 ONNX 引擎，无外部二进制），见 [knowledge-base.md](../knowledge/knowledge-base.md) |
| 向量化 / 索引 / 检索 | `embed.py`、`index.py`、`retrieve.py` | ✅ |
| 引用与来源标注 | `citations.py`、`hint.py` | ✅ 引用标号 `[n]` + 来源名 + 模型侧提示（见 [knowledge-base.md](../knowledge/knowledge-base.md)） |
| 权限门（哪些 Agent 可读） | `gate.py` | ✅ `allowed_agent_ids` allowlist，被拦按 policy_denied 处理 |
| 索引任务队列 | `jobs.py` | ✅（见 [knowledge-index-queue.md](../knowledge/knowledge-index-queue.md)） |
| 知识库工具（给模型用） | `tools.py` | ✅（`knowledge_search`，见 [knowledge-base.md](../knowledge/knowledge-base.md)） |
| 知识图谱（实体/关系抽取、图谱检索、构建进度） | `infra/knowledge/graph*.py` | ✅ 显式构建、任务进度、多跳/过滤检索、片段缓存、自动重建、实体详情、全链路敏感度过滤、实体别名/推荐/预览、社区摘要接入检索与引用、增量摘要、力导向画布交互，见 [knowledge-base.md](../knowledge/knowledge-base.md#知识图谱) |
| 跨知识库移动文档与文件夹 | `infra/knowledge/service.py` | ✅ 文档/文件夹跨库移动，保持片段与索引、写审计，见 [knowledge-base.md](../knowledge/knowledge-base.md#跨知识库移动) |

## 6. 记忆

| 能力 | Octop 位置 | 本项目 |
|---|---|---|
| 长期记忆后端 | `infra/agents/memory/backend.py` | ✅（见 [long-term-memory.md](../knowledge/long-term-memory.md)） |
| 记忆精简 / 压缩 | `memory/slim.py`、`slim_control.py` | ✅ 摘要式精简（见 [context-summary.md](../conversations/context-summary.md)） |
| 记忆可移植（导入导出） | `api/routers/memory_portable.py` | ✅ [单 Agent 专属记忆 JSON 导入导出](../knowledge/memory-portability.md) |

## 7. 模型与推理

| 能力 | Octop 位置 | 本项目 |
|---|---|---|
| 多提供商适配 | `infra/agents/providers`（14 文件） | ✅ 多上游路由 + 失败兜底 + 熔断（见 [ai-gateway.md](../models/ai-gateway.md)） |
| 提供商探测 / 预设 | `probe.py`、`presets.py`、`resolved.py` | ✅ [OpenAI-compatible 目录探测](../models/model-discovery.md) + 内置提供商预设清单与 Anthropic 适配器（见 [model-provider-presets.md](../models/model-provider-presets.md)） |
| 模型能力标记 / 推理力度 | `model_flags.py`、`reasoning.py`、`middleware/reasoning.py` | ✅ 已支持 [模型能力配置与三个推理适配器](../models/model-reasoning.md) + 能力可存进目录库并**可在界面上编辑**（见 [model-provider-presets.md](../models/model-provider-presets.md)）；不做自动探测 |
| OAuth 登录式提供商（Codex） | `codex_oauth.py`、`codex_apply.py` | ❌ |
| 本地模型：ONNX 目录/下载/服务 | `onnx_catalog.py`、`onnx_download.py`、`onnx_service.py`、`api/routers/onnx_models` | ✅ Ollama 调用与下载管理已实现（见 [local-model-ollama.md](../models/local-model-ollama.md) / [ollama-model-management.md](../models/ollama-model-management.md)）；**[ONNX 嵌入接入层](../models/onnx-embedding-backend.md)**、模型目录管理、受控目录下载与独立推理接口 `/api/v1/onnx/status`、`/api/v1/onnx/embeddings` 已做；模型文件仍不入仓库 |
| Ollama 模型管理 | `api/routers/ollama_models`、`ollama_download_store` | ✅ 调用（NDJSON + 工具调用）+ 模型下载/目录管理（见 [ollama-model-management.md](../models/ollama-model-management.md)） |

## 8. 网关与多渠道

| 能力 | Octop 位置 | 本项目 |
|---|---|---|
| 全局交互网关（WS / 流式 / 路由） | `infra/gateway`（55 文件，含 ws、media、process、slash） | ✅ HTTP + SSE + **[WS 网关](../integrations/ws-gateway.md)**（默认关闭；含 Origin 校验与前端接入，SSE 仍是主通道）+ **上游路由**（见 [ai-gateway.md](../models/ai-gateway.md)） |
| IM 渠道接入（钉钉扫码绑定等） | `gateway/channels`、`api/routers/channels` | ✅ 钉钉 / 企业微信 / 微信公众号文本接入（见 [multi-channel-gateway.md](../integrations/multi-channel-gateway.md)）；个人微信与富媒体不做 |
| 机器人创建器 | `gateway/bot_creators` | 🟡 后端/前端向导、`lark-oapi.register_app` 扫码链路与二维码 PNG 已做；真实飞书环境未联调 |
| 斜杠命令 | `gateway/slash`、`api/routers/slash` | ✅ [聊天页支持 /help 和 /new](../conversations/chat-slash-commands.md) + **服务端命令目录**（9 条只读命令，`GET /slash/commands` + 服务端执行）+ **多渠道分发与结果卡片**（见 [slash-commands.md](../conversations/slash-commands.md)） |
| HITL 审批流 | `gateway/hitl` | ✅（见 [hitl.md](../workflows/hitl.md)） |

## 9. 连接器与实例互联

| 能力 | Octop 位置 | 本项目 |
|---|---|---|
| 连接器目录 / 凭据 / OAuth | `infra/connectors`（54 文件、14,665 行）、`api/routers/connectors` | 🟡 **机制已做完**（目录 / 实例 / 两种作用域 / 加密凭证 / 执行期解析 / OAuth 授权与刷新 / 工具级与 Agent 级白名单 / CLI / 前端面板，默认关）；**缺的是内容**：catalog 24 条（覆盖 Octop 38 个内置连接器中的 15 个 + 另有 9 条 Octop 没有的），目录里的远端地址已逐条实测确证为厂商官方 MCP 端点，见 [connectors.md](../integrations/connectors.md) §4.13 |
| 实例互联（远程 Agent、HTTP 隧道、聊天中转） | `infra/bridge`（10 文件）、`api/routers/bridge` | ✅ **P0/P1/P2 已实现**（默认关；配对/hello/远程 Agent/消息流式/断开重连/审计/前端连接页/CLI/按连接限流/心跳与延迟/远程审批），见 [instance-bridge.md](../integrations/instance-bridge.md) |

## 10. 认证、用户与权限

| 能力 | Octop 位置 | 本项目 |
|---|---|---|
| OIDC / OAuth / LDAP 登录 | `api/routers/auth_oidc`、`auth_oauth`、`auth_ldap`、`infra/auth`（26 文件） | ✅ OIDC + **[OAuth 授权码与 LDAP 绑定](../governance/oauth-ldap.md)**（默认关） |
| 用户管理 / 角色 / 邀请 | `api/routers/users`、`user_roles`、`invites`、`infra/users` | ✅ 租户成员 + 用户账号 + **邀请与角色管理**（见 [membership-invitations.md](../governance/membership-invitations.md)） |
| 首启设置向导 / 密码文件 / TLS | `infra/setup`（15 文件）、`api/routers/setup`、`tls` | ✅ **[首启向导、密码文件与 TLS 已做](../operations/first-run-setup.md)**（免认证初始化端点 + 反代 TLS + `BOOTSTRAP_ADMIN_PASSWORD_FILE` 挂载文件读口令） |
| SSO Cookie 会话 | `api/common/sso_cookie.py` | ✅ **[Cookie 会话 + CSRF 双提交](../governance/cookie-session.md)**（默认关；cookie 与 CSRF 同一开关） |

## 11. 运维与可观测

| 能力 | Octop 位置 | 本项目 |
|---|---|---|
| 可观测（trace / 日志） | `api/routers/observability`、`agents/settings/langfuse.py` | ✅（OpenTelemetry） |
| 用量统计 / 导出 xlsx | `api/common/usage_xlsx.py`、`api/routers/usage` | ✅ 用量报表、token 口径与 [XLSX 趋势导出](../operations/usage-xlsx-export.md) |
| 备份与恢复 | `infra/backup`（9 文件）、`api/routers/backup` | ✅ 已支持 [组织页手动导出与合并恢复](../operations/backup.md)；**自动调度 + 远端镜像已落地**（系统级 cron 循环 + 保留份数 + WebDAV 远端 StorageBackend + 失败可见，默认关闭，见 [backup-schedule.md](../operations/backup-schedule.md)） |
| 自更新 | `api/routers/update`、`update_store` | ✅ **版本信息 + 更新可用性检查**（不做「下载并替换二进制」——docker 形态下更新是拉新镜像，见 [version-and-update-check.md](../operations/version-and-update-check.md)） |
| 存储后端抽象 | `api/routers/storage_backends` | ✅ `StorageBackend` 协议 + 本地实现 + **WebDAV / S3 兼容（MinIO / OSS / TOS）远端实现** + 可插拔注册（行为与抽象化前逐字节一致），见 [storage-backends.md](../operations/storage-backends.md) |
| 环境变量管理 | `api/routers/envs` | ✅ **[运行时配置管理](../operations/runtime-settings.md)**：租户级覆盖 + 加密落库 + 热生效（显式环境变量仍是最终控制权） |

## 12. 端与多模态

| 能力 | Octop 位置 | 本项目 |
|---|---|---|
| 语音 STT / TTS | `infra/voice`、`api/routers/voice` | 🟡 基础接口、工具、聊天录音入口、WebSocket 实时滚动转写与租户音色管理已做；已支持主备供应商路由与自动切换，凭据仍由部署端配置 |
| 媒体生成（图片等） | `api/routers/media_generation`、`agents/settings/media_generation.py` | ✅ `media.generate_image`（图片）、异步 `media.generate_video`（视频）、`media.generate_audio`（语音）均已实现；未配置 provider 时不注册；见 [visual-and-video.md](../tasks/visual-and-video.md) |
| 文件上传 / 附件 | `api/routers/uploads`、`api/common/attachments.py` | ✅ 支持[聊天文档、视觉图片与任意二进制附件](../conversations/chat-attachments.md)，**原件默认保留**并可随会话权限下载；非文本附件在开启原件保留时以原件形式保存；**知识库文档原件保留已做**（保留 / 按权限下载 / 删除清理 / 重新索引时回灌，见 [knowledge-originals.md](../knowledge/knowledge-originals.md)） |
| 工作区文件系统 / 终端 | `api/routers/workspace`、`filesystem`、`terminal`、`infra/agents/workspace` | ✅ 隔离执行器 + [受控命令控制台与终端会话](../tools/terminal.md)（白名单命令、逐条审计、会话工作区有 TTL；不是任意 shell） |
| 远程桌面 | `infra/desktop`、`api/routers/internal` 相关 | ❌ |
| 远程 Android | `infra/mobile`（adb / probe） | ❌ |
| 浏览器环境 | `infra/browser` | 🟡 [浏览器自动化](../tools/browser-automation.md)：装 `octop-browser==1.0.1` 独立库（不搬 Octop 的 1262 行路由胶水），P0/P1/P2 已落地（11 个工具 + 跳转守卫 + 会话面板 `/browser`），默认关闭；**已支持会话内录制回放和本地 Chrome 代理，尚无跨会话脚本库**（`eval_js` 已带双开关 + 强制审批） |
| 搜索 | `api/routers/search` | ✅ [工作区搜索](../knowledge/workspace-search.md)覆盖 Agent、会话、消息、记忆、知识库文档与产物元数据 + **产物内容检索与全文索引**（见 [artifact-search.md](../execution/artifact-search.md)） |
| ACP（IDE 协议） | `api/routers/acp`、`agents/settings/acp.py` | ❌ |

## 13. 自动化与主动能力

| 能力 | Octop 位置 | 本项目 |
|---|---|---|
| 定时任务 cron（增删改查 + 立即执行） | `infra/cron`（7 文件）、`api/routers/cron` | ✅（见 [cron.md](../workflows/cron.md)） |
| 主动关怀（proactive care） | `infra/proactive`、`api/routers/proactive_care` | ✅ [规则驱动主动决策层](../workflows/proactive-care.md)：结构化事件、条件匹配、静默时段、频控、每日上限、去重、默认人工复核、显式自动投递、解释/撤销/反馈与审计；模型自治不在 P0 范围 |
| 渠道推送 | `gateway/channels` | ✅ 入站回复 + 不跑 Agent 的主动推送（钉钉 sessionWebhook / robot batchSend、企微与公众号消息接口，见 [multi-channel-gateway.md](../integrations/multi-channel-gateway.md)） |

## 14. 平台化杂项

| 能力 | Octop 位置 | 本项目 |
|---|---|---|
| 国际化 i18n | `src/octop/i18n`、`api/routers/i18n` | ✅ 前端支持简体中文、英文及本地语言偏好；**后端错误文案也按语言翻译**（服务端偏好 > `Accept-Language` > 中文，规则引擎 + 机器翻译词表，默认关闭，见 [server-i18n.md](../operations/server-i18n.md)） |
| CLI（repl + 命令集） | `src/octop/cli`（commands / repl / support） | ✅（见 [sdk-cli.md](../integrations/sdk-cli.md)：零依赖 Python SDK + `agent-platform` 命令） |
| OpenAPI 元数据定制 | `api/openapi_meta.py` | ✅ 标签描述、API 说明、操作摘要补齐；`/openapi.json` 契约测试覆盖标签描述与摘要完整性 |
| 管理员后台 | `api/routers/admin` | ✅ 平台超管跨租户控制台（概览 / 租户 / 成员 / 密钥 / 审计 / 租户启停 + 前端控制台页），见 [admin-console.md](../governance/admin-console.md) |
| 偏好设置 | `api/routers/preferences` | ✅ 个人偏好按「租户 + 身份」存服务端 + 前端远端同步与设置页，见 [preferences.md](../client/preferences.md) |
| 专家目录 / 技能包安装等其余路由 | 见 §0 的 99 个路由文件 / 693 个端点 | ✅ 已审计：能力由资源化路由覆盖，不复制扁平文件布局；映射见 [octop-flat-route-map.md](octop-flat-route-map.md)；剩余具体能力归入 ACP / cloud / TLS 等独立缺口 |

---

## 15. 差距统计

| 状态 | 数量 | 说明 |
|---|---|---|
| ✅ 已有 | 74 | 对话、会话模式、会话分叉、**会话历史版本化**、上下文摘要、**上下文 token 分项**、payload 旁路、Agent CRUD、子代理、工具治理、MCP、执行器、HITL、知识库（解析/引用/读取门/扫描件 OCR）、索引队列、长期记忆及迁移、cron、**规则驱动主动关怀**、流式与续传、认证、多租户、限流、评测、OTel、审计链、**多上游路由与熔断**、用量与 token 口径、CLI、**插件市场与 UI 渲染宿主**、**技能包与 SkillHub**、**内置成品技能（Office 文档）**、**管理员后台**、**偏好设置**、**MCP 服务器管理 / 市场**、**存储后端抽象**、**二进制守卫与图片中间件**、**技能管理工具**、**代码仓库操作**、**多渠道网关（钉钉/企业微信/公众号文本）与渠道推送**、**专家目录（内容库 + 专家包机制 + 头像）**、**备份自动调度与远端镜像**、**服务端 i18n**、**运行时配置管理**、**版本信息与更新检查**、**人设运行时切换**、**工具目录 catalog**、**WS 网关（含前端接入）**、**斜杠命令多渠道分发与结果卡片**、**OAuth / LDAP 登录**、**用户邀请与角色管理**、**SSO Cookie 会话 + CSRF**、**模型能力配置界面**、**产物内容检索与全文索引**、**Ollama 下载管理**、**提供商预设与 Anthropic 适配**、**受控命令控制台与终端会话**、**实例互联 Bridge（连接页 / CLI / 限流 / 心跳 / 远程审批）**、**文件上传/原件、ONNX 独立推理、媒体生成、OpenAPI 元数据、Octop UI 渲染协议、扁平路由等价覆盖**等 |
| 🟡 部分 | 4 | **机制有、内容或末期没跟完**：连接器（机制全做完，catalog 24 条覆盖 Octop 38 个内置连接器中的 15 个——10 条直迁 + 3 条接厂商官方远程 MCP（百度地图 / 飞书 / 钉钉），Octop 当年写的是进程内适配器、厂商后来自己出了官方 MCP；另有 9 条是 Octop 没有的；Octop 余下 23 个不搬，其中 19 个仍是纯 gateway 适配器）、浏览器（P3 的 record-replay 与代理出口）、语音（实时滚动转写与音色管理已做，缺多供应商 provider 管理）、机器人创建器（扫码链路与二维码已做，真实飞书环境未联调） |
| ❌ 没有 | 4 | 远程桌面、远程 Android、ACP、Codex OAuth |

> 数字由 `scripts/count_inventory.py` 按表格行统计；改完表格重跑一次即可。
> 三行（✅ / 🟡 / ❌）必须齐全——缺一行会让 `--strict` 的合计比对直接跳过，
> 那正是这份表曾经失效的原因。

## 16. 「功能一样」要分四层看

**第一层：不依赖外部基础设施——已全部完成**

| 能力 | 状态 |
|---|---|
| 会话模式 Ask / Plan / Craft | ✅ `68287ff` |
| HITL 人工审批（挂起 → 批准/拒绝 → 续跑） | ✅ `e5bf6e3` |
| 定时任务 cron（进程内调度） | ✅ `b99d2b2` |
| 上下文压缩（摘要替代整条丢弃） | ✅ `072c456` |
| 长期记忆（词法召回 + 按需注入） | ✅ `0156a28` |
| 子代理（同进程派生子运行） | ✅ `3d4cd95` |
| 知识库 RAG（本地哈希向量，不依赖外部服务） | ✅ `1c6ad7c` |
| 引用标号 + 读取门 | ✅ `1331776` |
| 用量报表 | ✅ `6da4f8a` |
| 备份与恢复 | ✅ `ebe05ea` |
| 会话分叉 | ✅ `8aa6553` |
| 执行器镜像策略（摘要固定 + 白名单） | ✅ `b7f5c4c` |

**第二层：需要新基础设施或外部服务（尚未做）**

- 多渠道网关：**钉钉 / 企业微信 / 微信公众号文本接入已完成**（见 [multi-channel-gateway.md](../integrations/multi-channel-gateway.md)）；个人微信（无官方协议）、Slack、富媒体仍属本层；机器人创建器已提供后端手动/扫码框架
- 语音 STT/TTS：基础接口与工具已做，实时流式、Provider 管理与前端录音仍属本层
- 本地模型 ONNX / Ollama：模型下载、目录管理与独立推理已做
- 对象存储 / 自更新（需要外部存储与发布通道）
- 远程桌面 / Android / 浏览器（需要目标设备与网络）
- 连接器市场 / OAuth 集成（需要各家开发者凭据）：📋 已立项，设计稿见 [connectors.md](../integrations/connectors.md)
- 实例互联 bridge（需要双实例与隧道）：✅ P0/P1/P2 已实现（默认关；连接页 / CLI / 限流 / 心跳 / 远程审批），见 [instance-bridge.md](../integrations/instance-bridge.md)
- ACP（IDE 协议，需要 IDE 客户端）

**第三层：纯本地可做，但属于大工程（尚未做）**

- 专家目录：**已完成**——角色内容库（293 个角色 + 一键创建，含从 Octop 搬来的 22 个默认专家）、专家包机制（manifest 元数据：欢迎语 / 快捷提示 / 任务范例；捆绑 skills/ 与 agents/ 落库成普通 Agent 行；默认 Agent 按需创建）、头像与**市场发布**（签名 JSON 包 + 安装记录，见 [expert-market.md](../agents/expert-market.md)）都已落地，见 [agent-templates.md](../agents/agent-templates.md)、[agent-avatars.md](../agents/agent-avatars.md)
- 人设 MBTI：已完成（16 型档案 + 渲染 + 按人设创建 + 测评问卷，见 [persona-mbti.md](../agents/persona-mbti.md)）
- Git 仓库操作：已完成（状态 / 差异 / 提交记录 + 暂存与提交，见 [git-integration.md](../tools/git-integration.md)）
- 服务端 i18n、全局搜索扩展
- 管理后台、偏好设置、MCP 服务器管理 / 市场已完成（见 [admin-console.md](../governance/admin-console.md)、
  [preferences.md](../client/preferences.md)、[mcp-servers.md](../tools/mcp-servers.md)）；
  插件市场与 UI 渲染宿主已完成（见 [plugin-protocol.md](../tools/plugin-protocol.md)）；
  技能包与 SkillHub 已完成（见 [skill-packages.md](../tools/skill-packages.md)）；扫描件 OCR 已完成
  （见 [knowledge-base.md](../knowledge/knowledge-base.md)）

**第四层：不建议照搬**

- 99 个路由文件、693 个端点的扁平化设计（我们的多租户 + RBAC 是更严格的组织方式；
  已实测：Octop 全仓 0 处组织隔离字段、0 处 ORM 级租户过滤，见 §0.2）
- 原 26 个娱乐型内置插件（天气/番剧/tetris/表情包/吃啥）——那是产品内容，不是平台能力，
  v1.0.3b9 已把它们移出主仓，印证了这个判断
- 专家市场（v1.0.2b6 时 94 文件 / 25,552 行，v1.0.3b9 缩到 12 文件 / 5,585 行）——本质是内容运营体系，不是架构。
  注意区分：`subagents/library/` 那 271 个角色**我们已经搬了**。
  市场发布机制做的是「签名包 + 安装记录」的最小集合，不照搬 Octop 的市场侧实现，
  见 [expert-market.md](../agents/expert-market.md)
- 它的容器执行是按需安装 `opensandbox` SDK 的薄适配层，不是自研隔离后端

## 17. 批次状态

| 批次 | 功能 | 状态 |
|---|---|---|
| B1 | 会话模式 / HITL / cron | ✅ 全部完成 |
| B2 | 上下文压缩 / 长期记忆 / 子代理 | ✅ 全部完成 |
| B3 | 知识库 RAG / 用量报表 | ✅ 全部完成（RAG 用本地哈希向量，未接 embedding 服务） |
| 运维 | 备份恢复 / 执行器镜像策略 / 安全评审 | ✅ 完成 |
| 产品 | 会话分叉 / 知识库引用与读取门 / 文件上传解析 | ✅ 完成 |
| 平台 | 团队协作 / 插件协议 / AI 网关 / 工作流 DSL | ✅ 完成 |
| 生态 | 插件市场与 UI 渲染宿主 / 技能包与 SkillHub / 扫描件 OCR | ✅ 完成 |
| 平台化 | 管理员后台 / 偏好设置 / MCP 服务器管理 / 存储后端抽象 / 二进制守卫与图片中间件 | ✅ 完成 |
| 安全 | 资源级授权 ABAC（[abac.md](../governance/abac.md)）/ 按工具调用配额（[tool-call-quota.md](../governance/tool-call-quota.md)）/ 审计外部锚定（[audit-anchoring.md](../governance/audit-anchoring.md)）/ 用户组与按组共享（[user-groups.md](../governance/user-groups.md)） | ✅ 完成 |
| 渠道 | 钉钉 / 企业微信 / 微信公众号文本接入（验签、去重、主动推送、配置加密） | ✅ 完成（个人微信、富媒体不做；机器人创建器后端/前端向导与二维码已做） |
| 计划 V1.1 | 审批超时 / 多级审批、专家头像、表达式增强 + 沙箱脚本节点 | ✅ 全部已实现（见 [hitl.md](../workflows/hitl.md)、[agent-avatars.md](../agents/agent-avatars.md)、[workflow-expressions-and-script.md](../workflows/workflow-expressions-and-script.md)） |
| V1.0 | Agent Studio（单 Agent 工作台：配置 / 真实预览 / 发布） | ✅ 已实现，见 [agent-studio.md](../agents/agent-studio.md) |
| 计划 V1.2 | 专家市场发布、通用流程引擎、impersonation、语义缓存、Prompt 防火墙 | ✅ 全部已实现，逐项状态见 [planned-backlog.md](planned-backlog.md) §0 |

### 补充盘点：Octop 1fad0751

下表以仓库内 Octop 副本为参照，不计入 §15 的原基线统计。前三项已接入后端 API，当前交付范围如下。

- 文件检查点：运行详情提供差异、冲突原因和回退入口。已结束运行中的本地文本修改和新建可一起回退，修改恢复原内容，新建文件移除。先检查全部文件，执行中失败时尝试恢复之前已操作的文件。
- Agent MCP：Agent 编辑页可发布工具、复制连接配置和使用 Ask 模式测试。原生客户端携平台凭据向 `POST /api/v1/mcp/agents` 发送 MCP 请求。每次调用建立独立会话，沿用消息入口的权限、配额和审批。
- 强记忆：记忆页面可编辑手工资料，并逐条保留、暂停或恢复自动召回。候选按词汇重合识别，待审期间暂停自动召回。配置从下一次构造模型上下文时生效。可用人工标注样本测量误拦和漏拦。
- 文案辅助：聊天页可润色未发送草稿，为已有用户消息的会话生成标题。建议可编辑，确认后更新草稿或标题。标题以首条用户消息为主题依据。

### 强记忆评估

从实际使用中抽取并脱敏「手工资料、自动记忆」对，由人工独立标记两者是否存在冲突。相同主题但能同时成立的记录标为非冲突。样本应包含同义改写、过时偏好、主题相同但无冲突的记录，以及中英文记录。建议覆盖确切冲突和难例，并记录抽样范围。

将样本保存在本地 JSONL，每行包含 `id`、`profile`、`instructions`、`memory` 和布尔值 `conflict`。在 `backend` 目录运行 `python -m evals.memory_review <样本路径>`。报告包含精确率、召回率、误拦率和错例 ID，正文保留在输入文件。可用 `--threshold` 比较阈值，生产默认值不随评估改变。拟调整阈值时应另用未参与调参的样本复测。

| 优先级 | 缺口 | 本仓基础与首版验收 | Octop 参考（`api/routers/`） |
|---|---|---|---|
| P0 | 按轮次回退文件 | 基于现有执行与 Git 能力，先覆盖平台可追踪的工作区写入。按轮展示变更和 diff，预览后恢复。若文件在该轮后被修改，拒绝整次回退并指出冲突文件。 | `file_checkpoints.py` |
| P0 | Agent 作为 MCP 服务 | 在现有 MCP 客户端能力之外，允许外部客户端发现和调用显式开放的 Agent。复用运行、配额和审计，验证跨租户不可发现或调用。 | `agent_mcp.py` |
| P0 | 手工记忆优先与冲突治理 | 扩展现有长期记忆。用户编辑的资料在新会话生效，冲突的自动记忆进入待审并暂停自动召回，原记录可查看。 | `agent_files.py`、`memory_defaults.py` |
| P1 | 文案辅助（✅ 已实现，见 [text-assist.md](../conversations/text-assist.md)） | 复用模型网关，先支持聊天草稿润色和标题建议。结果作为预览，用户确认后才写入。 | `text_assist.py` |
| P1 | 用户组与资源共享（✅ 已实现，见 [user-groups.md](../governance/user-groups.md)） | 复用现有租户权限模型，先支持按组授权使用 Agent。验证移出组后相应授权失效。 | `user_groups.py` |
| P2 | 设备凭据 | 有桌面端或 CLI 登录需求时引入。登录后登记设备，凭设备凭据换短期令牌，吊销后无法再次换取。 | `auth_device.py` |
| P2 | 记忆空间共享 | 先定义记忆可见范围与同步冲突规则，再试点同一用户的两个客户端。验证客户端令牌可独立轮换和吊销。 | `memory_sharing.py`、`codex_memory_review.py` |
| P2 | 单 Agent 记忆维护 | 从现有备份恢复扩展到按 Agent 查看存储、备份和恢复。验证恢复范围及其他 Agent 的数据隔离。 | `memory_storage.py` |

按产品需求评估的候选还包括本地账号 MFA、托管 ACP Agent、独立决策模型路由，以及 §12 已列的语音、媒体生成、浏览器和远程桌面。

**下一步候选**（按依赖成本排序）：

1. ~~存储后端的 S3 / OSS / MinIO 实现~~（已落地：S3 兼容后端 + SigV4，见 [storage-backends.md](../operations/storage-backends.md) §3.5.1；WebDAV 之前已落地）
2. 语音、本地模型（需要外部服务）；多渠道网关的下一步是个人微信（非官方协议，不建议）、Slack 与富媒体
3. 私有化部署（**单副本 Helm 基线已落地**：`deploy/helm/prism`，含 Ingress / PDB / 迁移 Job / values / README，
   见 [private-deployment.md](../operations/private-deployment.md)；**余下的是多副本改造**——11 个进程内循环的清盘与租约
   化、浏览器会话外置、PVC 共享，属于大工程，目标版本 V1.5）
4. ~~已立项的九项~~（审批超时/多级审批、头像、脚本节点、专家市场、通用流程引擎、
   impersonation、语义缓存、Prompt 防火墙）**均已实现**，状态见
   [planned-backlog.md](planned-backlog.md) §0

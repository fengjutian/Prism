# Octop 功能全景与对齐基线

> 参考对象：`D:\GitHub\HomeMind\src\octop`（Octop / TencentCloud-Octop 的本地副本）
> 用途：作为「功能对齐」的基线清单——先看清对方有什么，再决定做什么。
> 状态标记：✅ 已有且经过测试 ｜ 🟡 部分具备 ｜ ❌ 没有
> 数字可用 `python scripts/count_inventory.py` 复核（`--strict` 在 §15 与实际不符时返回 1，可进 CI）。

## 0. 规模对照（先说清量级）

| 维度 | Octop | 本项目 |
|---|---|---|
| 后端 Python 文件 | 657 | 78 |
| 后端代码行 | ~125,000 | ~10,400 |
| API 路由模块 | 55 | 13（routes / tool / auth / run / skill / tenant / cron / approval / memory / knowledge / knowledge_upload / usage / backup） |
| 前端 | dashboard（React，含插件渲染宿主）+ desktop + mobile | 6 个 ts/tsx 文件、1,642 行（10 个视图） |
| 内建能力 | 26 个插件（air-quality、bilibili-anime、weather、tetris…） | 5 个（echo / current_time / artifact.read / spawn_subagent / knowledge_search） |
| 测试 | 未见统计 | 45 个文件、602 条用例（后端）+ 26 条 Rust 单测 + 浏览器 e2e |

**结论先行**：代码量仍差约 12 倍，但**第一层（不依赖外部基础设施）的差距已基本填平**；
剩下的差距集中在插件生态、团队协作、多渠道、多模态与各种端。

### 0.1 那 12 倍里有多少是「内容与生态」

按 Octop 仓库实测的目录行数拆开看，差距的**构成**比差距的**大小**更说明问题：

| Octop 目录 | 行数 | 性质 |
|---|---|---|
| `infra/agents/experts/` | 18,137 | 专家/形象/市场（内容运营） |
| `infra/gateway/` | 10,248 | IM 渠道 / 机器人 / 斜杠命令 |
| `infra/connectors/` | 8,094 | 连接器目录 / 凭据 / OAuth |
| `cli/` | 5,250 | 命令行 |
| `infra/setup/` | 2,594 | 首启向导 / TLS |
| `infra/agents/plugins/bundled/` | 2,277 | 26 个内置插件（全部是 weather / tetris / meme-maker / what-to-eat 这类消费级工具） |
| `infra/bridge/` + `desktop/` + `mobile/` | 5,516 | 实例互联 / 远程桌面 / 远程 Android |
| `i18n/` + `voice/` + `browser/` + `proactive/` | 2,691 | 国际化 / 语音 / 浏览器 / 主动关怀 |
| **小计（内容 / 生态 / 端）** | **≈ 54,800（占 44%）** | |
| **其余（Agent 运行时 + 治理 + 业务）** | **≈ 70,300** | |

也就是说：**去掉专家市场、娱乐插件、多渠道与各种端之后，核心差距约 6.7 倍，不是 12 倍。**
那 54,800 行是产品内容与生态运营，不是平台内核——照抄只会把内容负担引进来。

### 0.2 几个「它没有、我们净增」的维度

全量递归扫描 Octop 的 657 个 Python 文件得到的硬结论：

| 能力 | 本项目 | Octop | 说明 |
|---|---|---|---|
| 审计哈希链（`prev_hash` / `entry_hash`） | 有 | **0 处命中** | Octop 的审计日志是普通追加，没有防篡改链 |
| ORM 级租户过滤（`with_loader_criteria`） | 有 | **0 处命中** | 见下 |
| 组织隔离字段（`workspace_id` / `organization_id` / `org_id`） | 有 | **0 处命中** | Octop 全仓没有组织边界 |
| OpenTelemetry | 有 | 6 处命中 | Octop 基本没有链路追踪 |
| 容器沙箱执行后端 | Rust + Docker 自研 | 56 处命中 | Octop 只是按需安装 `opensandbox` SDK 的薄适配层（`infra/backend/opensandbox_deps.py`），没有资源限制、只读根、禁网、产物收集与校验 |

**Octop 里的 `tenant_id` 不是租户。** `infra/gateway.py:98` 的注释原文是
「by `InboundMessage.tenant_id` (== agent ULID)」——它把 agent 本身叫作 tenant，
用于消息路由归组。全仓 30 处 `tenant` 命中里，没有一处是组织隔离。

→ 我们的多租户不是「和它对齐」的项目，是**它根本没有的维度**。


---

## 1. 对话与线程

| 能力 | Octop 位置 | 本项目 |
|---|---|---|
| 多轮会话、消息持久化 | `infra/history`（17 文件）、`api/routers/agents` | ✅ |
| 会话模式 Ask / Plan / Craft | `infra/agents/conversation_mode.py` | ✅（见 [conversation-modes.md](conversation-modes.md)） |
| 线程版本化历史、轨迹事件 | `infra/history`（"legacy data is never migrated on read"） | 🟡 只有 `runs` / `run_events` |
| 线程分叉 fork | `infra/agents/threads/fork.py` | ✅（见 [conversation-fork.md](conversation-fork.md)） |
| 上下文占用分解 | `infra/agents/threads/context_breakdown.py` | ✅ 字符口径（见 [context-breakdown.md](context-breakdown.md)） |
| 历史摘要 / 压缩 / 超预算裁剪 | harness memory+slim（`infra/agents/memory/slim*.py`） | ✅（见 [context-summary.md](context-summary.md)、[context-trim.md](context-trim.md)） |
| 大 payload 旁路（artifact） | `middleware/octop_ui_offload.py` | ✅（见 [tool-result-offload.md](tool-result-offload.md)） |

## 2. Agent 运行时

| 能力 | Octop 位置 | 本项目 |
|---|---|---|
| Agent 定义 / 增删改查 | `infra/agents/manager.py`、`api/routers/agents` | ✅ |
| Agent 配置版本与回滚 | `api/routers/agents`（版本 / 发布） | ✅ 配置快照 + 回滚（见 [agent-versions.md](agent-versions.md)） |
| 专家（experts）目录、市场发布、默认 Agent | `infra/agents/experts`（76 文件：catalog / publish / market_creation / avatar…） | ❌ |
| 人设 persona + MBTI 档案 | `infra/agents/persona`、`api/routers/mbti` | ❌ |
| 子代理 subagents | `infra/agents/subagents/catalog.py`、`api/routers/subagents` | ✅（见 [subagents.md](subagents.md)） |
| 团队协作（host/member、任务分发） | `infra/agents/teams`（team_manager / jobs / welcome） | ❌ |
| 运行上限 / 运行时参数 | `infra/agents/settings/runtime_limits.py` | 🟡 只有 `max_tool_iterations` |
| 工具目录与默认开关 | `infra/agents/settings/tool_catalog.py` | 🟡 有 registry，无 catalog 概念 |

## 3. 工具、插件与治理

| 能力 | Octop 位置 | 本项目 |
|---|---|---|
| 工具注册 + JSON Schema 校验 | `infra/agents/plugins`、`api/routers/agent_tools` | ✅ |
| 服务端策略（deny-by-default）+ 审计 | `infra/agents/security/policy_store.py`、`tool_guard_rules.py` | ✅ |
| 插件系统 + 插件市场 + 插件 UI 渲染协议 | `infra/agents/plugins`（33 文件）、`bundled/` 26 个、dashboard `toolRenderers` | 🟡 插件协议已落地（本地目录发现 + 子进程执行，见 [plugin-protocol.md](plugin-protocol.md)）；市场与 UI 渲染协议未做 |
| Octop UI 渲染协议（`octop_ui.renderer`） | 26 个内置插件 | ❌ |
| MCP 客户端 | `api/routers/internal_mcp`、`infra/connectors` MCP builders | ✅（stdio、连接池） |
| MCP 服务器管理 / 市场 | `infra/connectors`（45 文件：catalog、credential、oauth） | ❌ 只支持环境变量声明 |
| 隔离执行器（Docker） | 本项目 `rust-executor`（对标物在 Octop 是 workspace/terminal） | ✅（见 [executor-input-mounts.md](executor-input-mounts.md)、[executor-network.md](executor-network.md)、[executor-stream-logs.md](executor-stream-logs.md)） |
| HITL 人工审批 | `infra/gateway/hitl`（store / coordinator / format）、`agents/security/hitl_session` | ✅（见 [hitl.md](hitl.md)） |
| 二进制读取守卫、图片工作区中间件 | `middleware/binary_read_guard.py`、`workspace_image.py` | ❌ |

## 4. 技能

| 能力 | Octop 位置 | 本项目 |
|---|---|---|
| 技能定义与绑定 Agent | `api/routers/skills`、`infra/skills` | ✅（简版：Skill 表 + skill_names + 管理界面 + 删除语义，见 [skills-ui.md](skills-ui.md)） |
| 技能包 / 安装 / 卸载 | `infra/skills/install.py`、`skill_packages*.py` | ❌ |
| SkillHub 市场（搜索、安装、上传） | `skillhub_market.py`、`skillhub_common.py`、`api/routers/skill_packages` | ❌ |
| 演示文稿等成品技能 | `infra/skills/presentation.py` | ❌ |
| 技能管理技能（skill-manager） | `infra/agents/builtin_skills/skill-manager` | ❌ |

## 5. 知识库（RAG 全链路）

| 能力 | Octop 位置 | 本项目 |
|---|---|---|
| 知识库 CRUD | `infra/knowledge/service.py`、`api/routers/knowledge_bases` | ✅ |
| 解析 / OCR / 分块 | `parse.py`、`ocr.py`、`chunk.py` | 🟡 txt/md/csv/log/html/pdf/**docx/xlsx** 文本解析与切块已实现；扫描版 PDF 的 OCR 未实现 |
| 向量化 / 索引 / 检索 | `embed.py`、`index.py`、`retrieve.py` | ✅ |
| 引用与来源标注 | `citations.py`、`hint.py` | ✅ 引用标号 `[n]` + 来源名 + 模型侧提示（见 [knowledge-base.md](knowledge-base.md)） |
| 权限门（哪些 Agent 可读） | `gate.py` | ✅ `allowed_agent_ids` allowlist，被拦按 policy_denied 处理 |
| 索引任务队列 | `jobs.py` | ❌ 导入是同步的，没有后台任务队列 |
| 知识库工具（给模型用） | `tools.py` | ✅（`knowledge_search`，见 [knowledge-base.md](knowledge-base.md)） |

## 6. 记忆

| 能力 | Octop 位置 | 本项目 |
|---|---|---|
| 长期记忆后端 | `infra/agents/memory/backend.py` | ✅（见 [long-term-memory.md](long-term-memory.md)） |
| 记忆精简 / 压缩 | `memory/slim.py`、`slim_control.py` | ✅ 摘要式精简（见 [context-summary.md](context-summary.md)） |
| 记忆可移植（导入导出） | `api/routers/memory_portable.py` | ❌ |

## 7. 模型与推理

| 能力 | Octop 位置 | 本项目 |
|---|---|---|
| 多提供商适配 | `infra/agents/providers`（14 文件） | 🟡 只有 `OpenAICompatibleProvider` + Mock |
| 提供商探测 / 预设 | `probe.py`、`presets.py`、`resolved.py` | ❌ |
| 模型能力标记 / 推理力度 | `model_flags.py`、`reasoning.py`、`middleware/reasoning.py` | ❌ |
| OAuth 登录式提供商（Codex） | `codex_oauth.py`、`codex_apply.py` | ❌ |
| 本地模型：ONNX 目录/下载/服务 | `onnx_catalog.py`、`onnx_download.py`、`onnx_service.py`、`api/routers/onnx_models` | 🟡 Ollama 调用已实现（见 [local-model-ollama.md](local-model-ollama.md)）；ONNX 推理与模型下载管理未做 |
| Ollama 模型管理 | `api/routers/ollama_models`、`ollama_download_store` | 🟡 只做调用（NDJSON + 工具调用），模型下载/目录管理未做 |

## 8. 网关与多渠道

| 能力 | Octop 位置 | 本项目 |
|---|---|---|
| 全局交互网关（WS / 流式 / 路由） | `infra/gateway`（55 文件，含 ws、media、process、slash） | 🟡 只有 HTTP + SSE |
| IM 渠道接入（钉钉扫码绑定等） | `gateway/channels`、`api/routers/channels` | 🟡 通用 webhook 通道已实现（见 [webhook-channel.md](webhook-channel.md)）；各平台签名与事件适配未做 |
| 机器人创建器 | `gateway/bot_creators` | ❌ |
| 斜杠命令 | `gateway/slash`、`api/routers/slash` | 🟡 命令目录 + 仪表盘执行已做（见 [slash-commands.md](slash-commands.md)）；通道接入与 `/compact` 未做 |
| HITL 审批流 | `gateway/hitl` | ✅（见 [hitl.md](hitl.md)） |

## 9. 连接器与实例互联

| 能力 | Octop 位置 | 本项目 |
|---|---|---|
| 连接器目录 / 凭据 / OAuth | `infra/connectors`（45 文件）、`api/routers/connectors` | ❌ |
| 实例互联（远程 Agent、HTTP 隧道、聊天中转） | `infra/bridge`（10 文件）、`api/routers/bridge` | ❌ |

## 10. 认证、用户与权限

| 能力 | Octop 位置 | 本项目 |
|---|---|---|
| OIDC / OAuth / LDAP 登录 | `api/routers/auth_oidc`、`auth_oauth`、`auth_ldap`、`infra/auth`（26 文件） | 🟡 只有 OIDC（API Key + JWT） |
| 用户管理 / 角色 / 邀请 | `api/routers/users`、`user_roles`、`invites`、`infra/users` | 🟡 只有租户成员（subject→role） |
| 首启设置向导 / 密码文件 / TLS | `infra/setup`（15 文件）、`api/routers/setup`、`tls` | 🟡 只有 bootstrap admin key |
| SSO Cookie 会话 | `api/common/sso_cookie.py` | ❌ |

## 11. 运维与可观测

| 能力 | Octop 位置 | 本项目 |
|---|---|---|
| 可观测（trace / 日志） | `api/routers/observability`、`agents/settings/langfuse.py` | ✅（OpenTelemetry） |
| 审计与合规 | `api/routers/admin`（审计）、`infra/audit` | ✅ 哈希链 + 审计视图（链校验 + 前缀筛选 + 分页，见 [audit-view.md](audit-view.md)） |
| 用量统计 / 导出 xlsx | `api/common/usage_xlsx.py`、`api/routers/usage` | 🟡 用量报表与 xlsx 导出已实现（运行次数、字符数与 token 口径），无金额换算 |
| 备份与恢复 | `infra/backup`（9 文件）、`api/routers/backup` | ✅（见 [backup.md](backup.md)） |
| 自更新 | `api/routers/update`、`update_store` | ❌ |
| 存储后端抽象 | `api/routers/storage_backends` | ❌ |
| 环境变量管理 | `api/routers/envs` | 🟡 只有 `.env` |

## 12. 端与多模态

| 能力 | Octop 位置 | 本项目 |
|---|---|---|
| 语音 STT / TTS | `infra/voice`、`api/routers/voice` | ❌ |
| 媒体生成（图片等） | `api/routers/media_generation`、`agents/settings/media_generation.py` | ❌ |
| 文件上传 / 附件 | `api/routers/uploads`、`api/common/attachments.py` | 🟡 知识库上传 + **聊天附件**（只存解析后的文本，不存原件；不支持原件预览/下载与图片音视频） |
| 工作区文件系统 / 终端 | `api/routers/workspace`、`filesystem`、`terminal`、`infra/agents/workspace` | 🟡 隔离执行器已实现，但只挂只读 workspace + 只读输入，不提供交互式终端 |
| 远程桌面 | `infra/desktop`、`api/routers/internal` 相关 | ❌ |
| 远程 Android | `infra/mobile`（adb / probe） | ❌ |
| 浏览器环境 | `infra/browser` | ❌ |
| 搜索 | `api/routers/search` | ✅ 跨会话/消息/Agent/工具/知识库（子串匹配，非语义检索） |
| ACP（IDE 协议） | `api/routers/acp`、`agents/settings/acp.py` | ❌ |

## 13. 自动化与主动能力

| 能力 | Octop 位置 | 本项目 |
|---|---|---|
| 定时任务 cron（增删改查 + 立即执行） | `infra/cron`（7 文件）、`api/routers/cron` | ✅（见 [cron.md](cron.md)） |
| 主动关怀（proactive care） | `infra/proactive`、`api/routers/proactive_care` | ❌ |
| 渠道推送 | `gateway/channels` | ❌ |

## 14. 平台化杂项

| 能力 | Octop 位置 | 本项目 |
|---|---|---|
| 国际化 i18n | `src/octop/i18n`、`api/routers/i18n` | ❌ |
| CLI（repl + 命令集） | `src/octop/cli`（commands / repl / support） | ❌ |
| OpenAPI 元数据定制 | `api/openapi_meta.py` | 🟡 有 `/openapi.json` 测试 |
| 管理员后台 | `api/routers/admin` | ❌ |
| 偏好设置 | `api/routers/preferences` | ❌ |
| 专家目录 / 技能包安装等其余路由 | 见 §0 的 55 个路由 | ❌ |

---

## 15. 差距统计

| 状态 | 数量 | 说明 |
|---|---|---|
| ✅ 已有 | 28 | 对话、会话模式、会话分叉、上下文摘要、上下文占用分解、payload 旁路、Agent CRUD、**Agent 配置版本与回滚**、子代理、工具治理、MCP、执行器、HITL、知识库（解析/引用/读取门）、长期记忆、cron、流式与续传、认证、多租户、限流、评测、OTel、审计链、**审计视图**、备份恢复、全局搜索、用量 xlsx 导出 |
| 🟡 部分 | 19 | 技能（无包管理）、模型（单提供商）、网关（仅 HTTP+SSE）、**斜杠命令（目录 + 仪表盘执行，通道接入未做）**、认证（仅 OIDC）、运维（用量/环境变量）、附件（聊天附件只存文本，无原件预览/下载）、插件（协议已落地，市场/UI 协议未做）等 |
| ❌ 没有 | 34 | 插件市场与 UI 渲染协议、团队协作、专家/人设、多渠道、连接器市场、bridge、语音/媒体、端、i18n、CLI… |

> 数字由 `scripts/count_inventory.py` 按表格行统计；改完表格重跑一次即可。

## 16. 「功能一样」要分四层看

**第一层：不依赖外部基础设施——已全部完成**

| 能力 | 状态 |
|---|---|
| 会话模式 Ask / Plan / Craft | ✅ `68287ff` |
| HITL 人工审批（挂起 → 批准/拒绝 → 续跑） | ✅ `e5bf6e3` |
| 定时任务 cron（进程内调度） | ✅ `b99d2b2` |
| 上下文压缩（摘要替代整条丢弃） | ✅ `072c456` |
| 上下文占用分解（分项占用 + 超预算标记） | ✅ `94791c7` |
| 上下文超预算裁剪（成对丢弃、超预算如实上报） | ✅ `e2a1668` |
| 长期记忆（词法召回 + 按需注入） | ✅ `0156a28` |
| 子代理（同进程派生子运行） | ✅ `3d4cd95` |
| 知识库 RAG（本地哈希向量，不依赖外部服务） | ✅ `1c6ad7c` |
| 引用标号 + 读取门 | ✅ `1331776` |
| 用量报表 | ✅ `6da4f8a` |
| 备份与恢复 | ✅ `ebe05ea` |
| 会话分叉 | ✅ `8aa6553` |
| 执行器镜像策略（摘要固定 + 白名单） | ✅ `b7f5c4c` |
| 执行器网络白名单（平台白名单 + host 永禁） | ✅ `17f425b` |
| 执行器流式日志（容器输出边跑边进事件流） | ✅ `7e7301f` |
| 聊天附件（上传解析成文本 + 注入上下文 + 落在历史里） | ✅ `9e8fbe4` |
| 全局搜索（跨会话/消息/Agent/工具/知识库） | ✅ `f5365ae` |

**第二层：需要新基础设施或外部服务（尚未做）**

- 多渠道网关（钉钉/微信/Slack，需要公网回调 + 凭据）
- 语音 STT/TTS（模型文件或云 API）
- 本地模型 ONNX / Ollama（需要模型下载与运行时）
- 对象存储 / 自更新（需要外部存储与发布通道）
- 远程桌面 / Android / 浏览器（需要目标设备与网络）
- 连接器市场 / OAuth 集成（需要各家开发者凭据）
- 实例互联 bridge（需要双实例与隧道）
- ACP（IDE 协议，需要 IDE 客户端）

**第三层：纯本地可做，但属于大工程（尚未做）**

- 插件市场与 UI 渲染协议（Octop 的 `octop_ui`）——插件协议本身已落地
  （见 [plugin-protocol.md](plugin-protocol.md)），剩下的是市场与前端渲染宿主
- 技能包 / SkillHub 市场
- 团队协作（host/member、任务分发）
- 专家目录 / 人设 MBTI
- 全局搜索、i18n、CLI、管理后台
- docx/xlsx 解析、OCR、聊天附件已做（见第一层）；剩下的只是 OCR 与
  附件原件的预览/下载

**第四层：不建议照搬**

- 55 个路由的扁平化设计（我们的多租户 + RBAC 是更严格的组织方式；
  已实测：Octop 全仓 0 处组织隔离字段、0 处 ORM 级租户过滤，见 §0.2）
- 26 个娱乐型内置插件（天气/番剧/tetris/表情包/吃啥）——那是产品内容，不是平台能力
- 专家市场（76 文件 / 18,137 行，占它 `infra/agents` 的一半）——本质是内容运营体系，不是架构
- 它的容器执行是按需安装 `opensandbox` SDK 的薄适配层，不是自研隔离后端

## 17. 批次状态

| 批次 | 功能 | 状态 |
|---|---|---|
| B1 | 会话模式 / HITL / cron | ✅ 全部完成 |
| B2 | 上下文压缩 / 长期记忆 / 子代理 | ✅ 全部完成 |
| B3 | 知识库 RAG / 用量报表 | ✅ 全部完成（RAG 用本地哈希向量，未接 embedding 服务） |
| 运维 | 备份恢复 / 执行器镜像策略 / 安全评审 | ✅ 完成 |
| 产品 | 会话分叉 / 知识库引用与读取门 / 文件上传解析 / 聊天附件 | ✅ 完成 |

**下一步候选**（按依赖成本排序）：

1. 插件体系最小版：本地插件目录 + 工具注册，不做市场与 UI 渲染协议（纯本地）
2. 团队协作：多 Agent 分工与任务分发（纯本地，中等规模）
3. OCR（扫描版 PDF）、附件原件预览/下载（纯本地，小）
4. 多渠道网关、语音、本地模型（需要外部服务）

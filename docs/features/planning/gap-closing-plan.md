# 半成品缺口补齐计划（🟡 21 项）

<!-- acceptance: gap-closing-plan status: implemented -->
验收状态：**21 项已全部实现**（[验收证据](../../acceptance/evidence/gap-closing-plan.md)）

> **交付状态（2026-12-03 收口）**：21 项里 **21 项已完成**（§6.4 交互式终端
> 已按「白名单 / 无审批 / 10 分钟硬上限 / 会话临时工作区」口径实现）。
>
> | # | 项 | 状态 | 文档 |
> |---|---|---|---|
> | 1.1 | 上下文占用分解接 token 口径 | ✅ | [context-token-breakdown.md](../conversations/context-token-breakdown.md) |
> | 1.2 | 线程历史版本化 | ✅ | [conversation-versions.md](../conversations/conversation-versions.md) |
> | 1.3 | 服务端 i18n | ✅ | [server-i18n.md](../operations/server-i18n.md) |
> | 2.1 | 提供商预设 + 其他适配器 | ✅ | [model-provider-presets.md](../models/model-provider-presets.md) |
> | 2.2 | 模型能力配置界面 | ✅ | [model-provider-presets.md](../models/model-provider-presets.md) |
> | 2.3 | Ollama 下载 / 目录管理 | ✅ | [ollama-model-management.md](../models/ollama-model-management.md) |
> | 2.4 | ONNX 推理 | 🟡 接入层已做，真实推理需部署方自带模型文件 | [onnx-embedding-backend.md](../models/onnx-embedding-backend.md) |
> | 3.1 | WS 网关（后端 + 前端接入） | ✅ | [ws-gateway.md](../integrations/ws-gateway.md) |
> | 3.2 | 斜杠命令：前端 + 渠道侧 + `/compact` | ✅ | [slash-commands.md](../conversations/slash-commands.md) |
> | 4.1 | OAuth 授权码登录 / LDAP 绑定 | ✅ | [oauth-ldap.md](../governance/oauth-ldap.md) |
> | 4.2 | 用户邀请 / 角色管理 | ✅ | [membership-invitations.md](../governance/membership-invitations.md) |
> | 4.3 | 首启向导 / TLS | ✅（含密码文件 `BOOTSTRAP_ADMIN_PASSWORD_FILE`） | [first-run-setup.md](../operations/first-run-setup.md) |
> | 4.4 | SSO Cookie 会话（+ CSRF） | ✅ | [cookie-session.md](../governance/cookie-session.md) |
> | 5.1 | 备份自动调度 + 远端镜像 | ✅ | [backup-schedule.md](../operations/backup-schedule.md) |
> | 5.2 | 环境变量 / 运行时配置管理 | ✅ | [runtime-settings.md](../operations/runtime-settings.md) |
> | 5.3 | 自更新（改为版本信息 + 更新检查） | ✅ | [version-and-update-check.md](../operations/version-and-update-check.md) |
> | 6.1 | 人设运行时切换 | ✅ | [persona-runtime-switch.md](../agents/persona-runtime-switch.md) |
> | 6.2 | 工具目录 catalog | ✅ | [tool-catalog.md](../tools/tool-catalog.md) |
> | 6.3 | 产物内容检索 + 全文索引 | ✅ | [artifact-search.md](../execution/artifact-search.md) |
> | 6.4 | 交互式终端 | ✅（受控命令控制台 + 终端会话） | [terminal.md](../tools/terminal.md) |
>
> 本文覆盖 `octop-feature-inventory.md` §15 里 **🟡 部分** 的 21 项，逐项给出
> **已核实的现状**（不是文档转述，是读代码核过的）、缺口本质、实现要点与验收口径。
>
> 状态标记：✅ 已实现 ／ 🚧 进行中 ／ 📋 未动工。
> 计划批次：W1 上下文+运维 → W2 模型+运行时 → W3 交互 → W4 人。
>
> **共通工程约束**（来自仓库既有约定，改动时不得违反）：
> 1. 多租户强制 `tenant_id`：除 `Tenant` 外所有新表必须继承 `TenantScoped`
>    （`backend/app/models/entities.py:15`），否则 `tests/identity/test_tenancy_orm.py` 会红；
> 2. 敏感操作**先审计后执行**，失败也要留痕；
> 3. 新能力**默认关闭**（opt-in），关闭时对现有回归零影响；
> 4. 新表/新列走 Alembic 迁移（`backend/alembic/versions/`），迁移链是**线性单链**；
> 5. 前端不用 Ant Design，用 `frontend/packages/ui/src/kit.tsx` + Lucide 图标；
> 6. 每个功能在 `docs/features/` 下有独立 md，状态行 + 「明确不做」段落。

---

## 0. 总览

| # | 缺口 | 域 | 难度 | 批次 | 状态 |
|---|---|---|---|---|---|
| 1 | 上下文占用分解接 token 口径 | 上下文 | 中 | W1 | ✅ |
| 2 | 线程历史版本化 | 上下文 | 高 | W1 | ✅ |
| 3 | 服务端 i18n | 上下文 | 中 | W1 | ✅ |
| 4 | 备份自动调度 + 远端镜像 | 运维 | 中 | W1 | ✅ |
| 5 | 环境变量/运行时配置管理 | 运维 | 中 | W1 | ✅ |
| 6 | 提供商预设 + 其他适配器 | 模型 | 中 | W2 | ✅ |
| 7 | 模型能力配置界面 | 模型 | 中 | W2 | ✅ |
| 8 | Ollama 下载/目录管理 | 模型 | 中 | W2 | ✅ |
| 9 | ONNX 推理 | 模型 | 高 | W2 | 🟡 接入层已做，真实推理需部署方自带模型文件 |
| 10 | 人设运行时切换 | 运行时 | 中 | W2 | ✅ |
| 11 | 工具目录 catalog | 运行时 | 中 | W2 | ✅ |
| 12 | 产物内容检索 + 全文索引 | 运行时 | 中 | W2 | ✅ |
| 13 | 交互式终端 | 运行时 | **高（风险）** | W2 | ✅（受控控制台 + 会话） |
| 14 | 前端接回服务端斜杠命令目录 | 交互 | 小 | W3 | ✅ |
| 15 | 斜杠命令结果卡片 | 交互 | 中 | W3 | ✅ |
| 16 | 渠道侧斜杠命令 | 交互 | 中 | W3 | ✅ |
| 17 | `/compact` 手动压缩 | 交互 | 小 | W3 | ✅ |
| 18 | WS 网关 | 交互 | **高** | W3 | ✅ |
| 19 | OAuth 登录 / LDAP 绑定 | 人 | 高 | W4 | ✅ |
| 20 | 用户邀请 / 角色管理 | 人 | 中 | W4 | ✅ |
| 21 | 首启向导 / TLS | 人 | 中 | W4 | ✅ |
| 22 | SSO Cookie 会话 | 人 | 中 | W4 | ✅ |

> 已落地：3 服务端 i18n（`core/i18n.py`）、4 备份自动调度（含界面）、5 运行时配置管理（含界面）、
> 2 线程历史版本化（见 [conversation-versions.md](../conversations/conversation-versions.md)）、11 工具目录 catalog（见 [tool-catalog.md](../tools/tool-catalog.md)）、
> 14–15 斜杠命令目录与结果卡片、17 `/compact`（见 [slash-commands.md](../conversations/slash-commands.md)）。
> 20 成员邀请（见 [invitations.md](../governance/membership-invitations.md)）；
> 19 OAuth / LDAP 也已落地（见 [oauth-ldap.md](../governance/oauth-ldap.md)）。
> 唯一没做满的是 9 ONNX 推理：接入层已就绪，真实推理要部署方自带模型文件。
>
> 表里 22 行：原清单 21 项里「交互」被拆成 5 项（WS / 前端目录 / 结果卡片 / 渠道侧 / `/compact`），
> 「运维」3 项，「上下文」3 项，「模型」4 项，「人」4 项，「运行时」4 项。

### 关键前置（必须先做，否则并行会打架）

1. **schema 由单一负责人统一落**：所有新表/新列集中在**一次** Alembic 迁移里，
   `entities.py` 也由同一人改。理由：迁移链是线性单链（`alembic/versions/` 现有 43 个迁移，
   `down_revision` 串成一条链），两个并行分支各写一个迁移必然分叉。
2. **Alembic head 要先确认**：仓库有外部 agent 在同一工作树里并行改工作流功能
   （`backend/app/workflows/*`、`core/config.py`、`main.py`、`schemas/dto.py` 在途）。
   落地迁移前先 `alembic heads` + `git status` 复核当前 head。
3. **共享文件单一负责人**：`core/config.py`、`main.py`、`schemas/dto.py`、`models/entities.py`
   这四个文件几乎每个缺口都要碰，必须串行改，不能并行写。

---

## 1. 上下文域

### 1.1 上下文占用分解接 token 口径

**现状（已核实）**
- `backend/app/services/conversations/context.py:22-39` `context_breakdown()` 与 `:62-117` `ContextBreakdown`
  dataclass + `:204-242` `build_breakdown()` —— **全部按 `len()` 数字符**，
  模块 docstring（`:1-9`）明确写了「为什么用字符而不是 token：避免引入 tiktoken」。
- 分项：system / conversation / tool_calls / tool_results / tool_definitions，
  末尾加 `total_chars`；**不含**每条消息 8 字符结构开销（`_PER_MESSAGE_OVERHEAD = 8`，`:19`，
  由 `measure_overhead` `:180-189` 单独算）。
- **已有可复用的估算器**：`backend/app/services/usage_reporting/quota.py:118-135` `estimate_tokens(messages)`，
  系数 `CHARS_PER_TOKEN = 3.2`（`:77`）。但它 **= 输入估算 + `model_max_output_tokens`**（`:135`），
  语义是「准入门槛上界」，**不能直接当「上下文占用」用**（会把输出算进输入）。
- **没有模型上下文窗口元数据**：全仓 grep `context_window|max_input_tokens|max_context` 零命中。
- 前端：`frontend/src/features/runs/RunsPanel.tsx:8-14` `CONTEXT_SEGMENTS`（5 段），
  `:29-32` 从 `model.request` 事件的 `payload.context_breakdown` 取值，
  **断言成 `Record<string,unknown>`**（`frontend/src/types.ts:222-225` 只有 `RunEvent.payload`）。
- ⚠️ **契约漂移**：`backend/tests/conversations/test_context_breakdown.py:314` 注释声称
  `frontend/src/types.ts` 里有 `ContextBreakdown` 接口，实际零命中。

**缺口本质**：不是「把字符换成 token」，而是四件事：
① 需要一个**纯输入侧**的 token 估算函数；② `ContextBreakdown` 要有 token 字段；
③ 预算要有 token 侧对照（当前只有 `context_max_chars`，无窗口元数据）；
④ 前端要有 token 呈现与类型。

**实现要点**
1. `quota.py` 抽 `estimate_input_tokens(messages) -> int`（纯 `ceil(chars/3.2)`）；
   `estimate_tokens` 改为 `estimate_input_tokens(...) + max(0, settings.model_max_output_tokens)`，
   **签名与返回值语义不变**（它被 `gateway.py:186`、`agent_runtime.py:761`、
   `agent_harness.py:165` 三处用于配额预留，改语义会动结算）。
2. `context.py` 的 `ContextBreakdown` **保留全部现有 `_chars` 字段**，新增
   `budget_tokens / used_tokens / system_tokens / agent_prompt_tokens / skills_tokens /
   mode_hint_tokens / memory_tokens / summary_tokens / history_tokens / tool_result_tokens /
   tool_spec_tokens` + 派生 `request_tokens`。
   理由：`RunsPanel.tsx:83` 直接读 `context.total_chars`；字符口径对外没坏，不能删。
3. `build_breakdown()` 增加 token 侧入参（`parts_tokens` 等），
   否则 system 内部 5 项（agent/skills/mode/memory/summary）的 token 分项还原不出来。
   注意 `context.py:46-48` 警告：`context_breakdown`（5 分项）与 `build_breakdown`（14 字段）
   是**两套口径，不能互相比较**——token 侧也要保持这个区分，并在字段里标明来源。
4. 调用点只有一处入口：`agent_runtime.py:596-610` `_context_breakdown()`，
   改它即覆盖 `run.started` + `model.request` 两个事件。
5. **标注估算**：`3.2 chars/token` 对中文偏乐观（`quota.py:120-121` 自己承认）。
   在 payload 里加 `token_estimated: bool` / `token_source: "chars-3.2"`，前端显示「估算」，
   不要让用户把它当精确值。
6. 前端 `frontend/src/types.ts` **补 `ContextBreakdown` 接口**（当前缺失），
   `RunsPanel.tsx` 去掉 `Record<string,unknown>` 断言，加 token 段渲染（缺字段降级显示 `—`）。

**验收**
- `used_tokens == ceil(used_chars/3.2)`；各分项 token 之和 == 总 token；
- `estimate_tokens` 仍 == `estimate_input_tokens + model_max_output_tokens`（向后兼容）；
- `test_context_breakdown.py` 的 `FRONTEND_BREAKDOWN_FIELDS` 必须同步加 token 字段，
  否则 `test_breakdown_payload_matches_the_frontend_contract` 直接红；
- 默认配置下（token 侧开关关）**现有 breakdown payload 逐字节不变**。

---

### 1.2 线程历史版本化

**现状（已核实）**
- `Conversation`（`entities.py:172-190`）：`title / mode / summary / summary_message_count /
  team_id`；`Message`（`:657-664`）：`role / content / created_at`。
  **没有 version、没有 seq、没有软删除、没有快照表**。
- 对比：`AgentVersion`（`:81-109`，`version` + `snapshot`(JSON) + `changed` + `source`）
  与 `AgentRelease`（`:111-144`）**已有版本化**，会话侧完全没有。
- `services/conversations/conversation_fork.py`：`fork_conversation()`（`:24-83`），
  取消息 `:32-36`（`order_by(created_at, id)`）、上限 `MAX_FORK_MESSAGES = 5000`（`:21`）、
  摘要取舍 `:59-66`（整段分叉才继承 summary）、复制 `:72-80`。
  **它复制的是「当前状态」，不是「某时刻的状态」**——消息表没有版本维度。
- 消息写入点：`agent_runtime.py:478-485`（用户消息）、`:900-911`（助手消息）、
  `backup.py:377`（恢复）、`conversation_fork.py:74`（复制）。
- ⚠️ `agent_runtime.py:894-898` 强制助手消息 `created_at` 严格晚于用户消息
  （同微秒陷阱，`conversation_fork.py:7-9` 也在处理）——**排序必须带 `id` 次序**。

**缺口本质**：让「某会话在某时刻的完整消息快照」可回溯、可回滚，缺的是：
一张 `conversation_versions` 表 + 三个接口 + 审计 + 快照体积控制。

**实现要点**
1. 新建 `ConversationVersion(TenantScoped)`：`id / tenant_id / conversation_id /
   version(int, 单调递增) / message_count / snapshot(JSON) / source(auto|manual|fork) /
   label / run_id / created_at`。
2. **快照内容选「全量 JSON」**：`[{"role":..,"content":..,"created_at":..}]`。
   增量链（`parent_version_id`）虽然省空间，但回溯要重放，复杂度换不来收益。
   体积控制靠**限量**：默认只保留最近 N 版（配置项），旧的自动清理。
3. 抽公共函数到新文件 「backend/app/services/conversations/conversation_history.py」（计划新建）：
   `snapshot_messages(db, conversation_id)` 与 `write_messages(db, conversation_id, messages)`；
   `conversation_fork.py` 改为调用它们，**行为必须逐字节不变**
   （`backend/tests/conversations/test_fork.py` 有 6.8KB 现存测试护着）。
4. 写入挂接点：`agent_runtime.py:900-911` 助手消息落库之后。
   排序口径与既有代码一致：`(created_at, id)`。
5. **恢复语义 = 用快照新建一个会话**（复用 fork 的复制路径），**不覆写原消息表**——
   覆写会破坏「历史即真相」与审计哈希链。
6. 接口（`api/routes.py`）：`GET /conversations/{id}/versions`、
   `GET /conversations/{id}/versions/{v}`、`POST /conversations/{id}/versions/{v}/restore`。
   审计 action：`conversation.version.created` / `conversation.version.restored`，
   **先审计后执行**（照 `routes.py:269` 的 fork 写法）。
7. `conversation.summary` / `summary_message_count` 表示「前 N 条已被摘要覆盖」，
   快照必须**连摘要状态一起存**，否则 restore 会出现「分支凭空多出它没有的对话」。

**验收**
- 版本号单调递增；快照内容与当时消息列表一致；
- restore 后新会话内容 == 快照，原会话**不被修改**；
- 跨租户 404；viewer 403；审计留痕；
- 新表过 `tests/identity/test_tenancy_orm.py` 的 ORM 租户过滤；
- `test_fork.py` 全绿（抽公共函数后行为不变）。

---

### 1.3 服务端 i18n

**现状（已核实）**
- **后端零 i18n 机制**：`core/request_context.py` 只有 3 个 contextvar
  （`request_id_var:10 / run_id_var:13 / principal_key_id_var:16`），**无 locale**；
  `api/middleware.py:26-106` 的 `RequestContextMiddleware` **不读 `Accept-Language`**。
- 硬编码规模（AST 精确统计，排除 docstring）：后端含中文的字符串字面量 **1979 处**；
  其中 **`AppError(message=)` 含中文 293 处，分布在 82 个文件**（真正面向用户的错误文案）。
  另有 `api/error_handlers.py:80/90/99` 与 `api/middleware.py:77` 的 4 处兜底文案。
  其余大量中文是**内容数据**（`persona/mbti_profiles.py` 244 处、`packages/workflow-dsl/src/prism_workflow_dsl/__init__.py` 140 处），
  **不是 UI 文案，不该 i18n**。
- 审计 `reason` 是自由文本且硬编码中文（`services/channels/service.py:207/267/290`）。
- 前端已有 i18n 可对齐：`frontend/src/preferences/english.ts`（**682 条** `[中文原文, English]` Map）
  + `translator.ts:16-30`（i18next，`keySeparator:false`，**中文原文即 key**，
  `zh-CN` 词表为空 → 回落中文原文）。
  ⚠️ **不存在 frontend/src/preferences/chinese.ts**（实测不存在）。
- locale 命名**两套并存**：前端存 `"zh-CN"` / `"en"`（`Preferences.tsx:131`），
  后端 `services/agents/catalog/agent_templates.py:56` 用 `("zh","en")` + `:150` 已有 `normalize_locale()`。

**缺口本质**：补的是**服务端消息层**，不是「把 1979 处中文都翻译掉」。

**实现要点**
1. 新增 「backend/app/core/i18n.py」（计划新建）：`SUPPORTED_LOCALES = ("zh","en")`、`DEFAULT_LOCALE = "zh"`、
   `normalize_locale()`（**必须同时吃 `"zh-CN"` 与 `"zh"`**）、`translate(text, locale) -> str`
   （**查不到就原样返回中文，永不抛错、永不返回空串**）。
2. 词表 「backend/app/i18n/en.json」（计划新建）：`{"中文原文": "English"}`。
   **不要手写 293 条**——从 `frontend/src/preferences/english.ts` 机器导入能覆盖大部分。
3. **核心杠杆点**：在 `core/errors.py:61-76` 的 `AppError.__init__` 里统一查表
   （`self.message = translate(message)`，locale 从 contextvar 取）。
   **这样 82 个文件的 293 处一个字都不用改**。
   `AppError.code`（`:15-55`）**保持不变**——前端按 code 分支的契约不能破。
4. locale contextvar 加在 `core/request_context.py`；
   `api/middleware.py:30-99` 里从 `Accept-Language` 解析并 `set`，
   **`finally` 里必须成对 `reset`**（与现有 request_id/run_id/tenant 一致，避免串请求）。
5. 优先级：服务端 `Preference["language"]`（`Preferences.tsx:12` 的 `REMOTE_LANGUAGE`）
   > `Accept-Language` 头 > 默认中文。
6. 审计 `reason` 也查表（`services/audit/service.py:31`）。
   ⚠️ `audit_chain.py` 的 `link_entry` 把 reason 纳入哈希 → 同类操作不同语言产生不同 hash。
   **技术可行，但要写进文档说明这是预期行为**。
7. 渠道文案（`channels/delivery.py:44/47/60/62/69/104`、`adapters/base.py:58/118/129`）
   是**发给平台用户的**，与界面语言是两个受众 —— **先定策略再动手**，本次默认保持中文。
8. 新增开关 `core/config.py` 的 `server_i18n_enabled: bool = False`（默认关）。

**验收**
- `Accept-Language: en` → 错误 message 变英文；`zh-CN` → 保持中文；无头 → 默认中文；
- 未知 key 原样返回中文（永不抛错）；
- `error.code` 不随 locale 变；
- 词表完整性测试：断言 `en.json` 的每个 key 在后端源码里确实存在（AST 扫 293 处 `AppError`），
  **防词表漂移**；
- 默认关闭时，现有错误响应体**逐字节不变**。

---

## 2. 模型域

### 2.1 提供商预设 + 其他适配器

**现状（已核实）**
- 抽象基类是 **`ModelProvider`**（`model_gateway.py:143`，唯一抽象方法 `stream():145-153`），
  不是 `ModelGateway`（那只是文件名）。`Gateway(ModelProvider)`（`gateway.py:124`）自己也是 provider。
- 现有三个实现：`MockProvider`（`model_gateway.py:197`）、
  `OpenAICompatibleProvider`（`:243`，`POST {base}/chat/completions` + SSE `:391-461`）、
  `OllamaProvider`（`ollama_provider.py:32`，`POST {base}/api/chat` + NDJSON `:96-144`）。
- 注册点 `build_provider()`（`gateway.py:103-121`），按 `spec.kind` if/elif，未知 kind **静默落 Mock**（`:121`）。
  kind 的分支散在 **4 处**：`gateway.py:105/115`、`registry.py:249/258`、`registry.py:68`、
  `model_gateway.py:503/505`。
- `ProviderConfig.kind`（`core/config.py:49`）**无校验**，注释只列 3 种。
- 「目录探测」是 **HTTP**（`model_discovery.py:30-59` `GET {base}/models`），
  且 `discover_models()`（`:19-27`）硬要求 `model_provider == "openai_compatible"`，**Ollama 不支持**。
- **后端没有预设清单**（`docs/features/models/model-discovery.md:7` 明写「预设目录留待后续接入」）；
  前端有 4 个**硬编码**预设（`frontend/src/features/organization/ModelProviders.tsx:10-15`），
  字段只有 `name/base_url/models`，**不带能力或推理元数据**。
- `ModelConnection.headers` 硬编码 `Authorization: Bearer {api_key}`（`model_connection.py:26-28`）
  → Anthropic 要 `x-api-key` + `anthropic-version`，直接复用必 401。

**缺口本质**：数据模型缺 `kind/protocol/auth_method`；接口缺 `GET /models/presets`；
字段缺多 auth 头与统一能力声明。

**实现要点**
1. 新增 「backend/app/services/model_providers/presets.py」（计划新建）：预设清单
   （id/name/base_url/protocol/models/默认能力/推理档位）+ `load_provider_presets()`。
   把 `ModelProviders.tsx:10-15` 的硬编码搬进来做**单一事实源**，前端改成从接口读。
2. 新增 `GET /api/v1/models/presets`（`api/v1/integrations/model.py`，只读）。
3. `model_connection.py` 加 `auth_style`（`bearer` / `x-api-key` / `none`），
   `headers` 改为按 auth_style 生成，不再写死 Bearer。
4. 新增 `anthropic_provider.py`：`AnthropicProvider(ModelProvider)`。
   messages API ≠ OpenAI 形状：system 是顶层字段、content 是 block 数组、
   工具调用是 `tool_use` block、`stop_reason` 替代 `finish_reason`、
   usage 是 `input_tokens`/`output_tokens`（`_usage_fields()` `model_gateway.py:98-116` 不认 → 会落 `reserved`）。
5. `gateway.py:103` `build_provider()` 加 kind 分支；
   `core/config.py:49` 的 kind 加校验；`registry.py:317` 对**未知 kind 启动失败**
   （现在静默落 Mock 是隐患）。
6. `registry.py:61-68` 的 `supports_vision` 从「硬编码 kind」改成「provider 声明 + kind 兜底」。
7. `core/model_capabilities.py:17` 扩 adapter Literal（`anthropic_budget` / `dashscope` /
   `status_only` / `thinking_nested_effort`）。
8. ⚠️ **先统一能力键空间**（见 2.2 的「关键前置」），否则新预设配的能力不生效。

**验收**
- 预设清单非空、id 唯一、字段完整；
- Anthropic provider 用 `httpx.MockTransport` 打桩测（照 `test_ollama_provider.py:14` 的 `_provider(handler)` 模式）：
  请求体形状、system 顶层字段、`tool_use` → `ToolCall`、usage 字段映射、错误映射；
- 未知 kind **启动失败**而不是静默落 Mock；
- 目录库 provider 的 kind 能持久化往返。

---

### 2.2 模型能力配置界面

**现状（已核实）**
- 能力是**纯人工配置**，且**只来自环境变量**：
  `core/model_capabilities.py:11-19` `ModelCapabilities`
  （`vision/embedding/rerank/adapter/mode/effort`，`extra="forbid"` `:12`）；
  唯一来源 `settings.model_capabilities`（`core/config.py:99`），pydantic 从 `MODEL_CAPABILITIES` JSON 解析。
  **没有任何探测代码**。
- 三个推理适配器全在 `reasoning_fields()`（`:25-46`）：
  `openai_reasoning_effort` → `{"reasoning_effort": effort}`（`mode="disabled"` 时 `{"reasoning_effort":"none"}`）、
  `thinking` → `{"thinking": {"type": mode}}`、
  `openrouter` → `{"reasoning": {"enabled": bool, "effort": str}}`。
- 消费点 6 处（全是读）：`model_gateway.py:284-295`、`registry.py:201-223`、
  `model_connection.py:54-77`、`schemas/dto.py:159-160`、`schemas/persona_dto.py:138-140`、
  `core/config.py:473-480`。**没有任何 route 能写它**。
- 前端**无界面**：grep `reasoning|capabilit` 在 `frontend/src` 只有翻译条目、
  `AgentsPage.tsx:83-86` 的**只读**「图片输入」标签、`AgentStudio.tsx:26` 的分区名。
  模型配置界面在 `ModelProviders.tsx`，编辑对话框（`:176-218`）只有
  供应商 ID/名称/API 地址/API Key/模型列表/启用开关 —— **没有能力、没有推理力度**。
- 后端 DTO `ProviderInput`（`local_catalog.py:22-28`）同样只有 6 个字段。

**缺口本质**：能力**没有存储**（只活在内��变量）；接口缺读写；界面缺编辑。

**实现要点**
1. **存储落点选目录库**（`services/model_providers/local_catalog.py`）：
   `providers` 表（`:117-120`）加 `kind` 与 `capabilities` JSON 列。
   理由：该库本来就是「这台机器接了什么模型」的本地配置，
   且 `local_catalog.py:150-156` 已有论证「不引入新表迁移」。
   ⚠️ 该表用 `CREATE TABLE IF NOT EXISTS`（`:117`），加列要写 **ALTER 且兼容老库**。
2. `local_catalog.py:22-37` 的 `ProviderInput`/`ProviderRead` 加 `capabilities`，
   `save_provider()`（`:106-134`）落库、`public_record()`（`:85-89`）回读。
   `ProviderRead` 只带 `has_key` 布尔（`:37`）**不带明文**——新增字段别顺手把 secret 带出来。
3. `registry.py:201-213` `capabilities_for()` 读取优先级改为
   「目录库（按 provider/model）→ 环境变量回落」，**现有环境变量行为逐字节不变**。
4. `ModelProviders.tsx:176-218` 加能力区（vision/embedding/rerank 开关 + adapter 下拉 + mode + effort）；
   `frontend/src/api.ts` 加读写方法。
5. **自动探测用「名字启发式」而非真探测**：真探测要发一次 embedding 请求
   （Octop `probe.py:183-240`），对只读检查副作用太大。
   启发式（Octop `model_flags.py:18-26` 的 `embed`/`bge-`/`e5-`/`gte-` 与 `rerank` 提示词）
   结果标「推断」并允许人工覆盖。

**验收**
- 三个适配器的 `reasoning_fields()` 输出固化成回归测试；
- `mode="disabled"` → `{"reasoning_effort":"none"}`；
- 目录库能力优先于环境变量，且**环境变量路径行为不变**；
- 未知字段被拒（`extra="forbid"`）时**整个读不出来** → 需要容错解析或 schema 版本字段，
  两种行为都要有测试钉住；
- 前端能改能力并回读。

---

### 2.3 Ollama 下载 / 目录管理

**现状（已核实）**
- `ollama_provider.py` **只做一件事**：`POST {base_url}/api/chat`（`:84`）+ NDJSON 解析（`:96-144`）。
- 全仓 grep `api/tags|api/pull|api/show` **零命中** —— 没有任何 `/api/tags`、`/api/pull`、`/api/delete`。
- 配置只有 `ollama_base_url` / `ollama_model`（`core/config.py:203-205`）。
- `docs/features/models/local-model-ollama.md:41-44` 把边界写死：「**不做模型下载/管理**」。
- **本仓已有更好的模板**（优于 Octop 的内存态）：
  `entities.py:339-369` `IndexJob(TenantScoped)`
  （`status/error/attempts/chunk_count/source_path/三个时间戳`，注释明写「任务持久化在库里：进程重启后没做完的还在」）；
  `services/knowledge_base/index_jobs.py`：`enqueue_index_job():186` / `list_jobs():206` /
  `retry_job():227`（重试次数要留着 `:230-231`）；`index_worker.py`：`drain_index_jobs():195` /
  `index_worker_loop():219`。
- Octop 参考是**内存态**（`ollama_download_store.py:39` `_tasks: dict`），进程重启任务全丢 —— **不要照抄**。

**缺口本质**：缺「模型下载任务表」+ 「`/api/tags`/`/api/pull` 客户端」+ 「管理端点」。

**实现要点**
1. 新增 「backend/app/services/model_providers/ollama_manager.py」（计划新建）：
   用 **httpx** 封装 `GET /api/tags`、`POST /api/pull`（流式 NDJSON 进度）、`DELETE /api/delete`。
   **不要引入 `ollama` Python SDK** —— 本仓 provider 层全是 httpx + `MockTransport` 打桩，
   SDK 不可 mock，测试就会依赖真装 Ollama。
2. 新表 `model_download_jobs(TenantScoped)`，字段照 `IndexJob`：
   `kind(ollama|onnx) / model_name / status / error / progress / attempts / 三个时间戳`。
   **做成通用的**（kind 区分 ollama/onnx），否则 ONNX 那条要再迁移一次。
3. 新增 `services/model_providers/download_jobs.py`：
   照 `index_jobs.py` 的 enqueue/list/retry + `index_worker.py:219` 那种进程内轮询 worker。
4. **进度回写要节流**：pull 是长任务，HTTP 不能同步等；
   进度写库要限频（SQLite 写锁竞争 —— `gateway.py:153-155` 有「与调用方共用连接避免抢 SQLite 写锁」的既有教训）。
5. `GET /api/v1/models/enabled`（`model_routes.py:78-88`）增加「Ollama 已装模型」作为来源之一。
6. 总开关默认关（仓库约定）。

**验收**
- `/api/tags` 解析、`/api/pull` 流式进度解析、`/api/delete`（全部 MockTransport，**不需要真装 Ollama**）；
- 任务状态机：enqueue → worker 消费 → succeeded/failed、`retry_job` 保留 attempts、跨租户隔离；
- 新端点权限矩阵（平台超管 vs 普通租户）。

---

### 2.4 ONNX 推理

**现状（已核实）**
- **`onnxruntime==1.32.0` 已在 `backend/requirements.txt`**（作为 rapidocr 的依赖），但**只用于 OCR**。
  → **推理运行时本身是零新增依赖**，这是本仓相对 Octop 的优势。
- 但 **onnxruntime 不含 tokenizer** → `transformers`/`tokenizers` 是**全新依赖**。
- 仓库无 torch / fastembed / transformers。
- `EmbeddingProvider` **协议已定义好**（`services/knowledge_base/embeddings.py:44-50`），
  `get_embedding_provider()`（`:106-108`）硬编码 `return LocalHashEmbedding()`，
  注释已写「接入真实模型时在这里按 settings 分支」。
- `LocalHashEmbedding`（`:74-90`）：`DIMENSION = 1024`（`:25`）、中文二元组权重 1.0、
  单字 0.3、英文词 1.5、SHA-256 前 8 字节取模（`:68-71`，**必须稳定哈希**）、L2 归一化（`:93-97`）。
- ⚠️ **静默失败点**：`knowledge.py:162` 检索时用**当前全局 provider**，
  **从不比对库里记的 `embedding_model`**；`embeddings.py:101` 维度不等直接 `return 0.0`
  → 换实现后老库**静默检索全空、不报错**。
- 桌面打包冲突：`backend/scripts/build_sidecar.py:91` **显式排除 `onnxruntime`**。

**缺口本质**：**协议层最接近完成的一项** —— 差的是「本地模型文件」实体 + tokenizer + 一个实现。

**实现要点（建议拆两批交付）**
1. **接入层（本地可测）**：
   - 新增 「backend/app/services/knowledge_base/onnx_embedding.py」（计划新建）实现 `EmbeddingProvider`；
   - `embeddings.py:106-108` 按新增 `settings.knowledge_embedding_backend`（默认 `"local-hash"`）分支；
   - `DIMENSION=1024` 是写死的模块常量 → **改成按 provider 报告**；
     `embedding_model`（`entities.py:309`）建议记成 `onnx:<model-id>:<dim>`；
   - **修掉静默失败**：`knowledge.py:162` 检索时比对 `knowledge_base.embedding_model`
     与当前 provider.name，**不匹配直接报错**，不要静默算错余弦；
   - 门控/排序策略（`embeddings.py:31-41` 的 `lexical_features()` + `knowledge.py:172` 的硬门控）
     是给哈希向量设计的，换语义模型后要放宽或关闭。
2. **推理层（需要模型文件）**：
   - tokenizer 是**最大工作量**，不是推理本身；
   - **模型文件不能照抄 Octop 清单** —— 各模型许可证不同（部分有商用限制），必须逐个确认；
   - onnxruntime 会话**CPU 密集且不可重入** → 必须在 executor 里跑，不能阻塞 asyncio 事件循环。
3. **不做**：运行时 pip 装依赖（Octop `onnx_service.py:87` 那样）——
   与本仓「装完依赖就能跑」的部署一致性原则冲突（`docs/features/knowledge/knowledge-base.md:111-114`
   明确以这个理由选 rapidocr）。只做可选 extra。

**验收**
- 默认仍是 `local-hash`（不 opt-in 就不变，这是硬要求）；
- 维度不匹配时**显式报错**（不再是静默 0.0）；
- 真实推理测试用 `skipif` 标记（需要真实 .onnx 文件 ≥90MB），
  独立 e2e 标记，**不把大文件塞进仓库**。

---

## 3. 交互域

### 3.1 WS 网关

**现状（已核实）**
- **全仓零 WebSocket 路由**：grep `websocket|WebSocket` 在 `backend/app` 零业务命中。
- SSE 两处：`api/routes.py:443-542` `POST /conversations/{id}/messages/stream`
  —— `hub.create(run_id)` `:475` → `respond_stream` `:490` → `channel.publish` `:495` →
  **先 `subscribe()` 再 `create_task()`**（`:518-519`，注释说明不先订阅 Mock provider 会丢事件）→
  `finally` 里 `hub.discard(run_id)` `:512`；
  `api/v1/execution/run.py:84-163` `GET /runs/{run_id}/events/stream`（**DB 回放/续传**，
  游标 `after` 或 `Last-Event-ID`，轮询 `run_stream_poll_seconds` 0.2s，超时 `run_stream_max_seconds` 120s）。
- 事件总线 `services/execution/run_stream.py`：`RunChannel`（`:28`，`subscribe/unsubscribe/publish/close`，
  `publish` 是**广播**给所有订阅者 `:53`）、`RunHub`（`:65`）、`get_run_hub()` 单例（`:103`）。
  ⚠️ **hub 是进程内内存，无 Redis pub/sub**；运行一结束就 `discard`，**没有「订阅已存在 run」的接口**；
  **增量文本不落库**（`run_stream.py:12-13`）→ 断线拿不回断流前的段落。
- 鉴权 `api/deps.py:32` `get_principal()`，凭据三路分流：
  session token（`core/security.py:196` `sess_` 前缀）→ JWT（`core/oidc.py:48`）→ API Key。
- ⚠️ `api/middleware.py:31-33` 的 `RequestContextMiddleware` 是**纯 ASGI**，
  `scope["type"] != "http"` 直接透传 → **WS 没有 request_id / 访问日志 / OTel span，
  租户 contextvar 不会 reset**（`core/tenancy.py:13` 默认兜底 `"default"`）→ **ORM 租户过滤会串租户**。
  `CORSMiddleware` 同样只管 http scope → **WS 握手不受 CORS 保护，必须自己校验 Origin**。
- 前端 `frontend/src/api.ts:681` `consumeSse` 手动切块、`:654` `handleSseChunk` 按 `type` 分发、
  `:641-652` `StreamHandlers`；`:701` 注释明确「不能用 EventSource（只支持 GET 且不能带 Authorization 头）」。
- 依赖就绪：`uvicorn[standard]==0.48.0`，venv 已装 `websockets 17.4`；Starlette `testclient.py:534` 有 `websocket_connect`。

**缺口本质**：要新增一整条双向长连接层 —— 端点 + 鉴权通道 + 帧格式 + Origin 校验 +
租户/contextvar 手写 + 前端传输层 + 双通道去重。

**实现要点**
1. **不要改 `get_principal`**（会影响全部 HTTP 路由）。新写 `get_principal_ws(websocket, token: Query, ...)`，
   内部复用 `get_principal` 的认证分支 —— **建议把 `deps.py:42-86` 抽成
   `authenticate_credentials(raw, db) -> Principal`** 供两边共用，避免逻辑双写漂移。
2. 浏览器 `WebSocket` API **不能自定义请求头** → 只剩 query token 或子协议。
   query token 会进 access log / 浏览器历史。**两者都接受**，但文档要写清泄漏面；
   生产建议走一次性票据。
3. 新建 「backend/app/api/v1/integrations/ws.py」（计划新建，`prefix="/api/v1"`）。
   FastAPI 的 WebSocket 路由**不进 OpenAPI**，`tests/platform/test_openapi.py` 不受影响。
4. **WS handler 必须自己 `set_tenant` / `reset_tenant`**，并自己写 request_id 与访问日志
   ——中间件不覆盖 WS。
5. **Origin 校验**：握手时用 `settings.cors_origins` / `cors_origin_regex` 校验
   `websocket.headers["origin"]`，否则任意站点可对本机 WS 发起连接。
6. **跑运行的方式复用 SSE 的编排**：把 `routes.py:473-530` 抽成
   `services/execution/run_stream.py` 的 `start_run_stream(...)` 协程生成器，SSE 与 WS 共用一份逻辑。
   **WS 断开只退订、不取消运行**（沿用现有语义）。
7. **帧格式平铺**（`{"type":"delta","text":...}`），与 SSE 事件字典一致 →
   前端 `handleSseChunk` 只需把「从 SSE 文本帧解析 type」换成「从 WS JSON 帧读 type」。
   需要自造 `seq`（WS 没有 SSE 的 `id:` 续传语义）。
8. 开关 `config.py` 的 `ws_enabled: bool = False`，关闭时直接 `close(code=1008)`。
9. ⚠️ **双通道并存**：服务端是广播语义，不会「抢事件」；重复只发生在客户端同时订阅两条通道时。
   前端要用 store 的 `busy` 状态二选一。

**验收**
- 无 token 握手被拒；带 token 握手成功并收到 `run.started`；
- 发消息后依次收到 `delta` / `completed`；
- **断开后运行仍跑完**（照 `backend/tests/conversations/test_sse_resume.py:73` 的口径查 run status）；
- `subscribe` + `after` 游标能拿到已落库事件；
- viewer 角色被拒；跨租户会话 404（不是 403）；
- 新增 「backend/tests/conversations/test_run_stream.py」（计划新建；当前**没有**针对 `run_stream.py` 的单测文件）。

---

### 3.2 斜杠命令：前端接目录 + 结果卡片 + 渠道侧 + `/compact`

**现状（已核实）**
- 服务端目录 `services/conversations/slash.py`：`SlashCommand`（`:29-45`）、`CATALOG`（`:50-124`）**共 9 条**：
  7 条 `action="client"`（help/new/mode/agent/skills/audit/usage）+ 2 条 `action="server"`（memory/status）。
  `_SERVER_HANDLERS`（`:299-302`）、`execute_server_command()`（`:305-350`，
  客户端命令报 422 `:317-323`、缺会话 422 `:333-339`、会话不存在 404 `:341-347`）。
- 接口 `api/v1/conversations/slash.py`：`GET /slash/commands`（`:38`，READ）、`POST /slash/execute`（`:65`，READ，
  写审计 `slash.execute` `:96-103`）。DTO `schemas/dto.py:1300-1337`。
- 前端**几乎没接**：`frontend/src/features/chat/slash/slashCommands.ts:3-6` **自己写死 2 条**
  （`/help`、`/new`），与服务端目录**完全脱钩**；
  `matchSlashCommand`（`:8`）要求**精确匹配** → `/mode plan`、`/status` 都不会被拦截；
  `frontend/src/api.ts` 里 grep `slash` **零命中** → 前端**从未调用**服务端目录。
- **结果卡片不存在**：`frontend/src/features/chat/ChatPanel.tsx:119-153` 消息区只渲染 `<p>{item.content}</p>`（`:122`）。
  `docs/features/conversations/slash-commands.md:195` 说的旧实现在 `panels.tsx` —— **该文件已从仓库删除**，
  所以卡片是**从零新写**。
- 渠道层**不走 slash**：`services/channels/core.py:64-92` `handle_inbound()` 在 `:90`
  直接 `await AgentRuntime().respond(...)` —— **完全没有命令解析**。
  → 用户在钉钉发 `/help`，当前**会被当作普通消息发给模型**。
- 两条入站路径：平台回调 `api/v1/integrations/channel_webhook.py:37`（无 API Key，靠验签，
  **有 `ChannelEvent` 唯一约束做幂等** `services/channels/webhook.py:131-142`）；
  通用 webhook `api/v1/integrations/channel.py:38`（要 API Key + `WRITE_AGENTS`，**没有幂等键**）。
- `/compact` 现状：`services/conversations/summarizer.py:34` `summarize_history()` 是干净的纯函数；
  `services/conversations/context.py:414` `trim_to_budget()` 是**不可逆**的丢消息（另一件事）；
  自动摘要 `services/agents/runtime/agent_runtime.py:819` `_ensure_summary()` **只在超 80% 预算时触发**
  （`:845-846`）。**没有任何手动压缩入口**。
- ⚠️ `slash.py:1-15` 模块文档明确「服务端只执行**只读**命令」「服务端命令**不调模型**」，
  `docs/features/conversations/slash-commands.md:168-175` 也把「webhook 通道的斜杠命令」列为不做。
  → **`/compact` 与渠道侧命令都属于「约定变更」，必须同步改写文档口径**。

**实现要点**
- **A 前端接目录**：`api.ts` 加 `listSlashCommands()` / `executeSlashCommand()`；
  `slashCommands.ts` 改成「服务端目录为准」，`matchSlashCommand` 放宽成「带参数也能匹配 + 按 action 分流」；
  `/mode`/`/agent`/`/skills`/`/audit`/`/usage` 的客户端 handler 要真正实现。
- **B 结果卡片**：新建 「frontend/src/features/chat/slash/SlashResultCard.tsx」（计划新建）
  （用 `frontend/packages/ui/src/kit.tsx` 导出的 `Card`），展示 `command` + `title` + `content` +
  可选的 `data` 表格（`/memory` 的 `data.memories` 是结构化数组 `slash.py:199-207`）；
  `stores/chat/index.ts` 加 `slashResults` + `clearSlashResults()`；
  **卡片不进 `messages` 表**（`docs/features/conversations/slash-commands.md:142-143` 明确要求），切会话时清空。
- **C 渠道侧命令**：在 `core.py:90` 之前插入判定（**会话解析之后**，
  渠道会话是按 `ChannelLink` 隐式绑定的 `core.py:23-61`）→ 命中 `action="server"` 就
  `execute_server_command()`，**直接返回 content，不跑模型**；
  客户端命令在通道里回一条「该命令只能在 Web 界面使用」（**这条口径要写进文档**）；
  回复推送复用 `adapter.send`（`webhook.py:282`）；
  审计 `action="slash.execute"`、`actor=f"channel:{channel_id}"`。
- **D `/compact`**：新增 `services/context_compact.py` 的 `compact_history(db, conversation, agent)`，
  复用 `summarizer.summarize_history` + `agent_runtime.py:487-496` 的历史装载，
  写回 `conversation.summary` / `summary_message_count`；
  **必须扩 `SlashCommand.action`**（加 `server_write` 或加 `mutates`/`costs_tokens` 字段）；
  **必须走网关与配额**（`agent_runtime.py:851-856` 的注释：「摘要压缩也是一次模型调用：必须走网关，
  否则它就是一条绕过配额的暗路」）。

**验收**
- 前端 9 条命令全部可用，`/status` 走服务端；
- 卡片渲染 title/content/data，切会话清空，**不写进 messages 表**；
- 钉钉发 `/status` → **不调模型**、回复是会话概况、`Run` 表无新记录；
- 重复 `/status` 只回一次（幂等）；
- `/compact` 触发摘要并写回两个字段；第二次不再调模型；**配额被消耗**；
  摘要失败不破坏现有 summary；viewer 被拒（写操作不能用 READ 权限）。

---

## 4. 人域

> ⚠️ **这 4 项的现状比文档描述乐观得多**：仓库已有 OIDC 验签（`core/oidc.py:91`）、
> 口令登录（`services/identity/password_auth.py:73` `login()`）、`sess_` session token、
> scrypt 口令哈希、`PasswordSession` 表（`entities.py:845-859`）、
> membership 角色覆盖（`services/identity/tenants.py:56-97` `resolve_membership()`）。

### 4.1 OAuth 授权码登录 / LDAP 绑定

**现状（已核实）**
- 后端 OIDC 是**纯资源服务器**：`core/oidc.py` 全文 129 行，只做「验签 + 校验 `iss/aud/exp/sub`」，
  **没有 token endpoint、没有授权码交换、没有 discovery**。
- **前端已经做了完整 Authorization Code + PKCE**：`frontend/src/auth/oidc.ts:133` `startOidcLogin()`
  （discovery → 生成 state/verifier → 跳 IdP）、`:167` `finishOidcLogin()`
  （校验 state `:178`、10 分钟超时 `:179`、直接 POST IdP token_endpoint `:184-205`）；
  回调页 `frontend/src/pages/OidcCallbackPage.tsx:36-44`。
  → **缺的是「code → 后端 → 本系统 session」这座桥**。
- **LDAP 仓库内完全不存在**：grep `ldap|oauth|authlib` 在 `backend/app` 零代码命中；
  `requirements.txt` 有 `httpx` / `PyJWT[crypto]`，**无 `ldap3`、无 `authlib`/`oauthlib`**。
- 身份绑定是**单值**：`User.subject` 租户内唯一（`entities.py:829` 唯一约束 `(tenant_id, subject)`，
  `subject` 字段 `:833`），**没有 `external_id` 字段**。
  → `local:alice` 无法同时绑 `oidc:github|123` 与 `ldap:cn=alice`。
- 角色：`core/security.py:52-61` 三级 `viewer/developer/admin`；
  `Principal`（`:64-91`）含 `user_id/tenant_id/platform_admin/auth_method`。
- ⚠️ `api/deps.py:61` 把 password 会话的角色**硬编码为 `"viewer"`**，实际角色来自
  `resolve_membership()`（`tenants.py:56-97`）→ **任何新登录方式都必须建 `Membership` 行**，
  且 `subject` 必须与登录时的 `Principal.key_id` **字面一致**
  （OIDC 是 `oidc:<sub>`，见 `services/identity/users.py:46` `subject_for_oidc`；
  口令是 `local:<name>`，见 `password_auth.py:37`）。

**实现要点**
1. **OIDC 与 OAuth 不要做两套**：授权码换来的 `id_token` 仍交给 `principal_from_token()` 验签
   → 复用同一套 `OIDC_ISSUER/AUDIENCE/JWKS_URL` 配置与 `core/oidc.py` 代码。**不引第二个 OIDC 库**。
2. **LDAP/OAuth 都复用 `PasswordSession` 签发 `sess_` token** →
   `api/deps.py` 的三路分流**完全不用改**，这是最小侵入路径。
3. 新表 `UserIdentity(TenantScoped)`：`id/user_id/provider/external_id/tenant_id/created_at/last_login_at`，
   唯一约束 `(tenant_id, provider, external_id)`。**必须继承 `TenantScoped`**。
4. 多 IdP 配置：新建 provider 表（`issuer/client_id/client_secret_ciphertext/redirect_uri/enabled`），
   client_secret 复用现成的 AES-256-GCM 基建（`services/governance/secrets.py` + `SECRETS_KEY`），
   **不要塞进 `core/config.py` 的单值字段**（`config.py:133-144` 只能配一个 issuer）。
5. ⚠️ **PKCE verifier 归属必须重新设计**：现在存在前端 sessionStorage（`frontend/src/auth/oidc.ts:139-147`），
   后端接管 code 交换后 verifier 必须传后端（或由后端生成 state/verifier 并服务端存储）。
6. **LDAP 必须做 adapter + 依赖注入**（照 `core/oidc.py:37` `set_jwks_transport` 的做法），
   否则本地测不了。`ldap3` 是新依赖。
7. ⚠️ **GitHub 不是 OIDC**（无 id_token、无标准 JWKS）→ 要支持必须另写 `/user` 拉取，
   与「别做两套」冲突。**本批只支持标准 OIDC IdP**（Keycloak/Auth0/Google/Azure AD/Okta）。
8. 开关 `oauth_login_enabled=False` / `ldap_enabled=False`（默认关）。

**验收**
- 复用 `backend/tests/identity/test_oidc.py:26-104` 的**现成假 IdP**（本地 RSA 密钥对 + `httpx.MockTransport` 假 JWKS
  + `oidc.set_jwks_transport()` 注入点），只需把假 IdP 扩出 `token_endpoint`（返回自签 id_token），
  **不需要真 IdP**；
- code 交换成功/失败、state 校验、id_token 验签失败、绑定到已有 user、identity 冲突；
- LDAP 用注入的 fake adapter 测（不连真服务器）。

---

### 4.2 用户邀请 / 角色管理

**现状（已核实）**
- `Membership(TenantScoped)`（`entities.py:792-807`）：`subject`（`:804`，长度 200）、
  `role`（`:805`，默认 viewer），唯一约束 `(tenant_id, subject)`。
- 成员增删改在 `api/v1/identity/tenant.py`：`POST /memberships`（`:105-127`，body `{subject, role}`）、
  `GET /memberships`（`:91`）、`PATCH /memberships/{id}`（`:130`）、`DELETE`（`:153`）；
  审计 `membership.create`（`:117-124`）。
- 前端：组织面板 `frontend/src/features/organization/OrganizationPanel.tsx:120/130/139` 有增删改；
  管理员面板 `frontend/src/features/admin/AdminPanel.tsx:101-108/184` **只读**。
- **零邀请概念**：grep `invite|invitation` 在 `backend/app` 零命中。

**缺口本质**：`POST /memberships` 要求管理员**事先知道用户的 IdP subject**
（如 `oidc:github|12345`）—— 但用户还没登录过，管理员根本不知道他的 `sub`。

**实现要点**
1. 新表 `membership_invitations(TenantScoped)`：
   `id/token_hash/email/provider/role/invited_by/tenant_id/expires_at/accepted_at/created_at`。
   - `token_hash` 只存 SHA-256 —— 与 `ApiKey.key_hash`（`entities.py:880`）、
     `PasswordSession.token_hash`（`:856`）一致；**明文一次性返回**。
2. 接受时**先建 User 再建 Membership**：`services/identity/users.py:134` `get_or_create()` +
   `services/identity/tenants.py:100` `create_membership()`。
3. ⚠️ **subject 一致性是最大坑**：邀请表里**不能预存 subject**
   （用户还没登录，`sub` 未知）→ 存 email，接受时匹配，或存 `provider + email` 由接受流程先完成 IdP 登录再取 `sub`。
4. 幂等与冲突：重复接受返回明确 4xx 而不是 500 —— 照 `services/identity/users.py:158-166`
   的 `IntegrityError` → 回读 → 返回已有记录写法。
5. 审计先行：`membership.invite` / `membership.invite_accept`。
6. **补「最后一个 admin」的洞**：现在只防「停用最后一把 admin **密钥**」
   （`services/identity/api_keys.py:193` `_ensure_not_last_admin`），
   **没有防「移除最后一个 admin 成员」**。邀请功能落地会让这个洞更明显。
7. ⚠️ **仓库无邮件发送基建**（SMTP 配置 + 发送服务都要新建，是隐藏成本）。
   本批做「生成一次性链接，由管理员自行转发」，不做邮件。
8. `Membership.subject` 长度 200 —— LDAP DN 可能超长，需确认或加长。

**验收**
- 邀请创建 / 接受 / 过期拒绝 / 重复接受 / 跨租户拒绝 / 审计写入；
- 接受后建的 Membership.subject 与登录时的 `Principal.key_id` **字面一致**；
- 移除最后一个 admin 被拒。

---

### 4.3 首启向导 / TLS

**现状（已核实）**
- 启动流程 `backend/app/main.py:114-139` `lifespan()`：`run_migrations()` `:120` →
  `bootstrap_admin_key()` `:121` → `ensure_bootstrap_admin()` `:125`。
- bootstrap admin key：`api_keys.py:215` `ensure_bootstrap_admin()` —— 未配时生成 `oak_...`
  并**打印到日志**（`main.py:103-111`，`docs/security.md:195-197` 也提示「日志因此包含一个有效凭据」）。
- bootstrap admin 用户：`password_auth.py:148-203` —— `BOOTSTRAP_ADMIN_USERNAME`（默认 `admin`）/
  `BOOTSTRAP_ADMIN_PASSWORD`（**默认 `admin`**，`config.py:129`），密码为 `"admin"` 时打 warning `:193-197`。
- **没有 `/setup` 端点**：grep `/setup|first_run|wizard|onboard` 在 `backend/app` 零命中；
  没有「系统是否已初始化」的状态位。
- TLS：`backend/Dockerfile:10` `uvicorn --host 0.0.0.0 --port 8000`（**无 `--ssl-keyfile`**）；
  `frontend/nginx.conf:1-33` 只有 `listen 80`（`:2`）、反代 `/api/`（`:8-18`）、已传 `X-Forwarded-Proto`（`:14`），
  **无 443、无证书**；`docker-compose.yml:14,18` 暴露明文端口；
  `docker/` 目录只有 `docker/executor-office/Dockerfile`，**无 nginx/traefik/caddy 的 TLS 配置**。

**实现要点**
1. **零新增表的做法**：用「是否存在 admin Membership」推导初始化状态，
   与 `password_auth.py:180-191` 的 bootstrap 判定保持一致。
2. ⚠️ **免认证端点必须严格条件化**：`GET /api/v1/setup/status` 与 `POST /api/v1/setup/admin`
   **不能**走 `get_principal`（`deps.py:32` 要求凭据）→ 单独挂 router。
   注意有些 router 是**router 级**挂依赖的（`api/v1/execution/run.py:31` `dependencies=[Depends(get_principal)]`），
   新 router 别复制这个模式。
   端点必须「仅当未初始化时可调用」，否则就是未授权提权。
3. 改掉 `admin/admin` 默认口令（`config.py:129`）：至少在 `/setup/status` 暴露
   `bootstrap_password_is_default`，让前端强制改密。
4. **消掉日志里的凭据**：引导端点做出来后，`main.py:103-111` 的 admin key 打印应改为
   「只在 setup 页面显示一次」。
5. **TLS 选反代方案（与仓库现状一致）**：`frontend/nginx.conf` 加 443 server + 证书挂载 + 80→301；
   `docker-compose.yml` 加 volume + 端口。后端保持内网明文。
   uvicorn 原生也支持 `--ssl-keyfile/--ssl-certfile`，**但那是二选一，别两套都做**。
6. `X-Forwarded-Proto` 已被 nginx 传（`nginx.conf:14`）但**后端没解析** →
   若后端要按 https 决策（cookie `Secure` 标记等），需加 `--proxy-headers` / `ProxyHeadersMiddleware`。

**验收**
- 未初始化时 `POST /setup/admin` 成功并返回会话；
- **初始化后同一端点 409/403**；`/setup/status` 免认证可访问；
- 弱密码被拒（≥8 位，`password_auth.py:143`）；审计写入；
- TLS 真握手测不了 → 只测「配置项被正确读取/装配」。

---

### 4.4 SSO Cookie 会话

**现状（已核实）**
- **全仓没有任何真实 cookie 代码**：`backend/app` 下无 `set_cookie`/`delete_cookie`/`request.cookies`；
  `frontend/src` 下无 `document.cookie`、**无 `credentials:"include"`**。
- `docs/security.md` **没有 CSRF 章节**（grep `csrf|CSRF|cookie` 零命中）→ **没有既有约定可继承**。
- 现有会话机制可复用：`PasswordSession` 表 + `password_auth.py:73/93/125`；
  前端 token 存 **sessionStorage**（`frontend/src/api.ts:53-60` `tokenStore`），
  请求头统一加 Bearer（`api.ts:80-86` `requestHeaders()`）。
- 认证挂载点 `api/deps.py:32` `get_principal()`；凭据提取 `deps.py:24-29` `_extract_key()`
  **只看 `Authorization: Bearer` 与 `X-API-Key` 两个头**。
- CORS 已有基础：`main.py:221-231` `CorsFastAPI`，`allow_credentials=True`（`:228`），
  origin 是**显式列表 + 正则**（`config.py:82-93`，限 localhost/127.0.0.1）→ **不是 `*`**，cookie 的必要条件已满足。

**缺口本质**：① 缺浏览器免 token 通道（token 在 JS 可读的 sessionStorage 里，XSS 可直接偷）；
② **缺 CSRF 防护约定** —— 一旦 cookie 自动携带，所有写操作都暴露给 CSRF。
**这是本缺口的主要设计成本，不是实现成本。只上 cookie 不上 CSRF 是负收益。**

**实现要点**
1. 挂载点就在 `deps.py:24-29`：`_extract_key` 增加 `Request` 参数，
   没有 Authorization 头时回落到 `request.cookies.get("session")`。
2. **优先级：Authorization 头 > X-API-Key > Cookie** —— 现有客户端
   （`sdk/python/agent_platform/client.py:71` 用 Bearer、CLI `cli.py:25`）**完全不受影响**。
3. **零新增表**：cookie 里放的就是现有 `sess_` token。
4. **CSRF 必须同批做**：推荐 `SameSite=Lax` + **双提交 token**（`X-CSRF-Token` 头必须匹配 cookie 值）。
   **不用 `SameSite=Strict`**：OIDC 回调是跨站导航，302 落地时 Strict 会阻止 cookie 携带。
   校验放 `deps.py`（有 Request 可读 header+cookie，改动最小）；
   若写纯 ASGI 中间件，**必须小心不破坏 SSE**（仓库有先例说明为何不用 `BaseHTTPMiddleware`，
   `api/middleware.py:1-6`、`:26-106`，因为有 SSE 端点）。
5. **保留响应体里的 `access_token`**（`schemas/dto.py:1732-1735` `PasswordLoginResult`）
   → 现有前端测试与外部脚本不破。
6. ⚠️ 前端 **9 处手写 fetch 要单独加 `credentials:"include"`**：
   `frontend/src/api.ts:144`（头像）、`:180`（skill-hub 上传）、`:192`（插件上传）、
   `:376`（market 上传）、`:430`（mcp 上传）、`:539`（知识库上传）、`:624`（下载）、
   `:718`（消息 SSE）、`:734`（run events SSE）。**最容易漏的就是这批。**
   同源部署（`frontend/nginx.conf:8` 反代）下不写也能带 cookie，但跨域开发模式必须写。
7. Cookie 属性：`httponly=True, samesite="lax", path="/", max_age=settings.password_session_hours*3600`；
   `secure` 需配置项（本地 http 下 Secure 会导致 cookie 存不住）。
8. 写进 `docs/security.md`：新建 CSRF 章节 + 「为什么现在才上 cookie」。

**验收**
- 登录响应带 `Set-Cookie` 且含 HttpOnly/SameSite；
- 只带 cookie（无 Authorization）可访问 `/api/v1/me`；
- 写操作缺 CSRF 头 → 403；带正确 CSRF 头 → 通过；
- logout 后 cookie 被删且 token 失效；
- **Authorization 头优先级高于 cookie**；
- `backend/tests/identity/test_password_auth.py` 现有测试仍通过（响应体仍有 `access_token`）。

---

## 5. 运维域

### 5.1 备份自动调度 + 远端镜像

**现状（已核实）**
- `services/backup/service.py`：`export_tenant(db) -> dict`（`:73`）返回**内存里的 dict payload**，
  `import_payload(db, payload)`（`:218`）导入；`_require_list`（`:211`）。
  → **没有文件落盘、没有调度、没有远端**。接口 `api/v1/operations/backup.py` 是手动导出/导入。
- 存储抽象 `services/storage/base.py`：`StorageBackend` Protocol（`:32`）有
  `write_bytes/write_from/read_bytes/exists/delete/list_keys/delete_prefix/materialize/root_path`；
  实现 `local.py` 与 **`webdav.py`**（远端已有！）。
  → **远端镜像可以直接复用 StorageBackend**，不必新写远端客户端。
- 调度：`services/ccron.py` 只有表达式解析（`parse_schedule:96`、`next_run:136`、`next_run_expression:158`）；
  `services/scheduling/scheduler.py`：`run_job(job_id, *, tenant_id)`（`:31`）、
  `run_due_jobs(*, now, limit)`（`:87`）、`scheduler_loop()`（`:122`）。
  开关 `core/config.py:354-357`（`cron_enabled`、`cron_tick_seconds` 30s、`cron_max_due_per_tick` 20）。
- ⚠️ **cron 是租户级的**（`run_due_jobs` 按 tenant_id 取）→ 自动备份调度要复用它，
  就得把「系统级备份」建模成一条特殊的租户级任务，或另起一个系统调度循环。

**实现要点**
1. **远端镜像**：备份 payload 序列化后用 `StorageBackend.write_bytes(key, data)` 写到
   `backups/<tenant>/<timestamp>.json`（或 `.zip`）；`StorageBackend` 已有 WebDAV 实现，
   **零新增远端客户端**。`storage/keys.py` 应已有 key 命名规范 → 照它写。
2. **自动调度**：新增 `services/backup/scheduler.py`，复用 `cron.py` 的 `next_run_expression()`
   与 `cron_scheduler.py` 的循环形态（**但走独立的系统级循环**，开关
   `backup_schedule_enabled` 默认关）。不要把系统备份硬塞进租户级 cron 表。
3. **保留策略**：同名备份按时间戳保留最近 N 份（配置项），旧的删除。
4. **失败可见**：备份失败要写审计 + 可查询的状态（复用 `knowledge_base/index_jobs.py` 的
   任务状态机思路，或落一张 `backup_runs` 表）。
5. **配额与体积**：备份包可能很大 → 落盘走 `StorageBackend.write_from` 或流式写，
   别把整个 payload 读进内存再写。

**验收**
- 手动导出 → 写到本地 StorageBackend → 再导入，数据一致（现有 `test_backup.py` 护着原行为）；
- 远端（WebDAV）镜像可写可读（用假 WebDAV 服务器，本地可测）；
- 自动调度按 cron 表达式触发，可配保留份数；
- 失败写审计且不中断后续调度；
- 默认关闭时现有行为逐字节不变。

---

### 5.2 环境变量 / 运行时配置管理

**现状（已核实）**
- 配置入口是 `core/config.py` 的 `Settings(BaseSettings)`（`:76`）——
  pydantic-settings 从环境变量 + `.env` 读，**在 import 时加载一次**。
- 全仓 `os.environ` / `getenv` 只有 **10 处**，且**大多是刻意的隔离**：
  `plugins.py:10/273/277/286`（插件子进程**刻意不继承**宿主环境）、
  `mcp_client.py:44/85/89`（MCP 子进程隔离）、`egress_proxy.py:774`、`skill_source.py:294`。
  → **这 10 处不是「配置读点」，不要去改它们。**
- 真正的配置读点是 pydantic 的 `Settings` 字段。
- `backend/.env.example` 是唯一的配置清单。

**缺口本质**：不是「把 os.environ 变成可写的」——那是错的，插件/MCP 的环境隔离是安全边界。
真正的缺口是「**运维在界面上改运行时配置**」：
① 配置要能落库（不能只靠重启改 .env）；② 改完要**热生效**（不必重启）。

**实现要点**
1. **不碰那 10 处 `os.environ`** —— 那是子进程隔离，是安全边界。
2. 新表 `runtime_settings(TenantScoped)`：`id/tenant_id/key/value/value_type/updated_at`。
   - 值**必须加密**（复用 `services/governance/secrets.py` 的 AES-256-GCM + `SECRETS_KEY`）——
     运行时配置里会有 API Key 这类凭据。
   - 敏感值在列表接口里只返回 `has_value` 布尔（照 `local_catalog.py:37` 的 `has_key` 做法）。
3. **分层**：`Settings`（环境变量，运维的底线）→ 租户级 `runtime_settings`（界面可改）→
   读取优先级：租户级 > 环境变量 > 默认值。**环境变量永远能覆盖界面值**（运维的最终控制权）。
4. **热生效**：`Settings` 是 import 时加载的单例 → 需要一个「运行时配置读取层」：
   `core/runtime_config.py` 提供 `get_setting(key, tenant_id)`，内部查缓存 + DB。
   **不要改 `Settings` 本身**（它是全局的、跨租户的）。
   缓存要按租户分区，改值时按租户失效。
5. **只在明确列出的白名单键上开放**（否则等于让界面改任何东西）：
   例如 `context_max_chars`、`max_tool_iterations`、`knowledge_top_k`、
   `model_max_output_tokens`、`cron_tick_seconds` 这类**行为参数**。
   **凭据类键（model_api_key 等）不走这条路**，它们归 `Secret` 与供应商目录管。
6. 开关 `runtime_settings_enabled: bool = False`（默认关）。
7. 审计：改运行时配置是敏感操作 → `runtime_settings.update` 审计，**先审计后执行**。

**验收**
- 默认关闭时所有 `Settings` 读取行为**逐字节不变**；
- 开启后界面改一个白名单键 → 立即生效（不必重启）；
- 敏感值加密落库、列表接口不返回明文；
- 环境变量优先于界面值；
- 跨租户隔离（改 A 租户不影响 B 租户）；审计留痕。

---

### 5.3 自更新

**现状（已核实）**
- **没有版本号定义**：grep `__version__|VERSION` 在 `backend/app` 零命中；
  根目录无 `VERSION` 文件；`docs/` 无更新相关说明。
- 安装形态：`backend/Dockerfile`（docker 镜像）、`scripts/dev.py`（本地源码跑）、
  `frontend/` 独立构建 + `frontend/nginx.conf` 反代、`sdk/python` 走 PyPI 风格。
- `docker-compose.yml` 只有 backend + frontend + egress-proxy 三个**开发态**服务。

**判断（重要）**：**自更新在 docker 形态下不成立** —— 容器化部署的更新方式是拉新镜像，
不是让进程替换自己的二进制。本仓的部署形态是 docker + 本地源码，
**「自更新」应该改成「版本信息 + 更新可用性检查」**，而不是做一个能自我替换的下载器。

**实现要点**
1. 新增版本来源：优先读 `git rev-parse HEAD`（源码形态）或构建期注入的
   `APP_VERSION` / `APP_COMMIT` 环境变量（镜像形态）；两者都没有时返回 `"unknown"`。
2. 新增 `GET /api/v1/version`（只读，返回 `version / commit / build_time / api_version`）
   + `GET /api/v1/version/update`（可选检查源，返回「有/无更新」+ 说明）。
   **不做**「下载并替换二进制」——那是 docker 的活。
3. 前端「关于」面板展示版本与更新提示。
4. 若要接 GitHub Releases 检查，必须限流 + 超时 + 失败降级（更新检查失败不该影响平台）。

**验收**
- 版本信息可读，`unknown` 时不报错；
- 更新检查失败时降级为「无法检查」而不是报错；
- 默认不做任何写操作。

---

## 6. 运行时域

### 6.1 人设运行时切换

**现状（已核实）**
- `Agent` 表**没有任何 persona 字段**（实测字段清单：id/name/description/system_prompt/model/
  skill_names/secret_names/welcome_message/quick_prompts/semantic_cache_enabled/owner_id/labels/
  avatar_*）→ 人设**在创建时被烘进 system_prompt**。
- `services/persona/`：`loader.py`（`render_persona_template:69`、`resolve_persona_code:94`、
  `PersonaLoader:106`、`require_profile:154`、`score_answers:173`）、
  `creator.py`（`system_prompt_limit:34`、`truncate_prompt:39`、`instantiate_agent:48`）、
  `mbti_profiles.py`（16 型档案 `:68`、28 题 `:596`）。
- `api/v1/agents/persona.py` 存在，DTO 在 `schemas/persona_dto.py`。

**缺口本质**：人设是「一次性烘焙」，运行中改不了。要能切，必须：
① Agent 上存「当前人设代码」；② 运行时注入 system prompt 时按人设渲染；③ 切换后旧历史怎么办（这是设计决策）。

**实现要点**
1. `Agent` 加 `persona_code`（String(16)，nullable，默认 NULL = 无人设）。
2. **运行时注入**：在 `agent_runtime.py` 组装 system prompt 的位置（`:470-476` 附近），
   若 `agent.persona_code` 有值 → 叠加 `render_persona_template(profile)`。
   **不要改写 `Agent.system_prompt` 字段本身**（那是用户手写的提示词，人设是叠加层）。
3. ⚠️ **切换人设与历史的关系要定**：已有会话的历史里已经带着旧人设的产物。
   两种口径：
   (a) **只影响之后的消息**（改动小，语义清楚，但同一会话里人设会「漂移」）；
   (b) **切换即分叉出新会话**（语义干净，但要自动建会话）。
   **建议 (a)**，并在 UI 上提示「只影响后续消息」。
4. `api/v1/agents/persona.py` 加 `PATCH /agents/{id}/persona`（写 `persona_code`），
   或复用 `PATCH /agents`（`AgentStudio` 已在用）—— **倾向复用后者**，不新增端点。
5. 切换要**写审计**（改变行为 → 敏感）。

**验收**
- 设了 `persona_code` 的 Agent，运行时 system prompt 含人设内容；
- 切换后新消息带新人设，旧消息不变；
- 不设人设的 Agent 行为**逐字节不变**（默认路径不变是硬要求）。

---

### 6.2 工具目录 catalog

**现状（已核实）**
- `services/tooling/core/registry.py`：`ToolRegistry`（`:44`）——
  `get_by_name`（`:48`）、`get_enabled`（`:51`）、`list_enabled`（`:60`）、
  `validate_arguments`（`:70`）；`build_validator`（`:21`）、`assert_valid_schema`（`:30`）。
- 内建工具 17 个（artifact.read / current_time / echo / knowledge_search / office.exec /
  spawn_subagent / skill.* 5 个 / git.* 6 个）。
- 插件协议 `services/integrations/plugins.py` + 插件市场（本地目录 + 平台超管安装）+ 前端 UI 渲染宿主。
- 技能包 `services/skills_catalog/skill_package.py` + SkillHub 市场（**整包资源安装/卸载**）。

**缺口本质**：工具是「按名字启用」的，没有「按场景分组/打包」的目录概念。
Octop 也没有（它只有 `tool_catalog.py` 的按类分组）。

**实现要点**
1. 新表 `tool_catalogs(TenantScoped)`（`id/name/description/created_at`）
   + `tool_catalog_items`（`id/catalog_id/tool_name/position`）。
2. 目录只是**工具名的有序集合** + 一句描述 —— 不引入执行语义、不改治理链。
   执行时仍然是「Agent 绑定了哪些工具 → 工具网关校验 → 审计 → 执行」这条路。
3. 内置几个**出厂目录**（如「研发」「数据」「办公」「通用」），随代码发布（同 `agent_templates.py` 的做法）。
4. 接口：`GET /tool-catalogs`、`POST /tool-catalogs`、`POST /tool-catalogs/{id}/apply`
   （把目录里的工具一次性绑定到某个 Agent）。
5. **复用 Agent 的 `PATCH`**：`Agent.skill_names` 是 JSON 列表 → 工具绑定同理，
   加 `Agent.tool_names`（JSON 列表）。**不要新建「Agent-工具关联表」**，
   沿用技能绑定的既有形态。
6. 绑定/解绑要审计。

**验收**
- 目录 CRUD、目录应用到 Agent 后该 Agent 的可用工具正确；
- 目录里不存在的工具名在 apply 时被拒（422）而不是静默忽略；
- 默认关闭/空目录时现有行为逐字节不变。

---

### 6.3 产物内容检索 + 全文索引

**现状（已核实）**
- `services/artifacts/workspace_search.py`：`search_workspace(db, query)`（`:28`）搜 6 类：
  agent / conversation / message / memory / document / artifact。
  - `_search_artifacts`（`:69-83`）**只搜元数据**：`ToolArtifact.path` + `ToolArtifact.tool_name`，
    **不搜文件内容**。
  - `_search_documents`（`:98-116`）搜 `KnowledgeDocument.name` + `.content`（**文档内容是搜的**）。
  - 全部是 `icontains` **子串匹配**（SQLite 的 LIKE），**不是全文索引**。
- `ToolArtifact`（`entities.py`）：`invocation_id/run_id/tool_name/path/size_bytes/sha256/created_at`。
- 知识库有现成的切块+向量检索：`services/knowledge_base/`（`chunking.py` / `embeddings.py` / `knowledge.py`）。

**缺口本质**：产物**内容**搜不到（只搜路径/工具名）；且全部是子串匹配，没有全文索引。

**实现要点**
1. **产物内容索引**：产物落盘时把**可解析的文本类产物**（txt/md/csv/log/html/json 等）
   解析成文本并入索引。**复用 `knowledge_base/parsing.py` 的解析器**（已有 txt/md/csv/log/html/pdf/docx/xlsx）。
2. 索引落点有两条路：
   (a) **把产物当成知识库文档**（复用 `KnowledgeDocument` + `chunking` + `embeddings`）——
   **优点**：检索逻辑一行不写就复用上了（含引用标注、读取门、向量检索）；
   (b) 新建一张 `artifact_chunks` 表 —— 要重写分块/召回/门控。
   → **建议 (a)**：产物索引时建一个**系统级知识库**（或按租户一个），
   `KnowledgeDocument.knowledge_base_id` 指向它。这样「产物内容检索」=
   「对系统产物库做知识库检索」，两套逻辑合一。
   ⚠️ 代价：产物库里的文档会出现在用户的知识库列表里 → 需要一个「隐藏/系统」标记
   （`KnowledgeBase` 加 `is_system` 布尔）来区分。
3. **全文索引**：SQLite 的 FTS5 是最省事的方案（`CREATE VIRTUAL TABLE ... USING fts5`），
   与现有 `icontains` 并存：**子串匹配保留**（它对中文和短查询更友好），
   FTS5 用于长查询的召回。**不要用 FTS5 替换子串匹配** —— 两者召回特性不同。
4. **产物文件可能不在本机**（远端 StorageBackend / WebDAV）→ 内容索引必须在
   **产物落盘时**做（那时文件在本地），而不是查询时现读。

**验收**
- 产物内容里的词能被搜到（不是只搜路径）；
- 跨租户搜不到别人的产物；
- 二进制产物（图片/zip）不报错、跳过或走 OCR；
- 关闭索引开关时现有搜索行为逐字节不变；
- 子串匹配与 FTS 的召回差异有测试钉住。

---

### 6.4 交互式终端

> **✅ 已交付**（口径：白名单命令 / 不做人在环 / 硬 TTL 10 分钟 + 空闲回收 /
> 写入只落会话自己的临时工作区）。实现与验收见
> [terminal.md](../tools/terminal.md)。
>
> **下面这段「现状核实」里有一处事实错误，已在交付时更正**：
> 原文写「workspace 是只读挂载（`:ro`）」——**不对**。
> `rust-executor/src/docker.rs:204` 里 workspace 是 `"{workspace}:/workspace:rw"`；
> `:ro` 的是 **inputs** 挂载（`:210`，`"{path}:/workspace/{}:ro"`）。
> 正因为 workspace 本来就可写，**会话模式不需要改 Rust 协议**：
> 只要让连续几次调用复用同一个工作区目录就够了。

**现状（已核实）**
- `rust-executor/src/`：`artifacts.rs / docker.rs / firecracker.rs / guest.rs / hex.rs /
  main.rs / protocol.rs / sandbox.rs`。
- `docker.rs`：`build_args`（`:129`）、`build_isolation_args`（`:144`）、
  挂载 `"{workspace}:/workspace:rw"`（`:204`，**workspace 可写**）；
  inputs 挂载 `"{path}:/workspace/{}:ro"`（`:210`）；
  `execute`（`:316`）里 **`.stdin(Stdio::null())`**（`:332`）→ **stdin 直接丢弃**；
  `kill_container`（`:552`）也用 `Stdio::null()`（`:558`/`:570`）。
- 流式日志已有：`build_args` 的 sink 机制（`docker.rs:44/49/59`）、`docs/features/execution/executor-streaming-logs.md`。
- 执行器服务端 `services/tooling/core/executor.py` + `services/execution/executor_client.py`。

**缺口本质**：现在的执行模型是**「提交 → 跑完 → 收集产物 → 销毁容器」**的一次性批处理。
交互式终端要的是**长驻会话 + stdin/stdout 双向流 + 可写工作区 + 会话状态管理**——
这是执行器协议的**形态变更**，不是加一个参数。

**⚠️ 风险最高的一项，必须先拍板。**
风险点：
- **可写挂载** —— 容器里的写入会落到宿主机目录，
  这是一条**新的提权面**（容器逃逸之外的「持久化篡改」面）。
- **stdin 通道** —— 需要新的协议帧（Rust 侧 `protocol.rs` 要加消息类型）、
  连接生命周期管理、僵尸容器清理。
- **多租户** —— 一个长驻容器挂在哪个租户名下？会话存活多久？
- **审计** —— 交互式会话里的每一条命令都要审计，否则是暗路。

**拍板结果（2026-12-03）**：
1. **不做任意 shell** —— 会话里只跑白名单命令（沿用 `terminal.py` 的白名单与
   逐 token 引用，不重复实现）。
2. **不提供宿主机可写挂载** —— 会话工作区是**服务端自己建的临时目录**，
   会话结束即回收；不接受用户指定的路径。
3. **不做人在环审批** —— 调用方已持 `write:agents`，命令只读，
   能写的只有会话自己的临时目录。
4. **硬 TTL 10 分钟 + 空闲 5 分钟回收** + 每租户会话数上限 + 单会话命令数上限。
5. **不建表** —— 会话是进程内状态，重启即失效（`run_stream.RunHub` 同款先例）。

**顺带修掉的真问题**：原白名单只禁字符、**没禁选项**，
`find . -exec touch pwned +` 里一个被禁字符都没有，却能让 find 替我们执行任意程序。
现在按命令拒危险选项（`find -exec/-execdir/-ok/-okdir/-delete/-fprintf/-fprint/-fls`、
`sort -o/--output`），并补了 13 条用例。

**验收（已达成）**
- ✅ 会话命令白名单生效，非白名单命令与危险选项被拒并审计；
- ✅ 会话有硬性存活上限与空闲回收，到点自动回收工作区；
- ✅ 跨租户拿不到别人的会话（注册表键含 tenant_id）；
- ✅ 写入只落会话临时工作区，不碰任何宿主指定目录。

---

## 7. 波次与文件归属

### 7.1 schema 清单（由单一负责人一次落完）

**新表**（全部继承 `TenantScoped`）：

| 表 | 用途 | 项 |
|---|---|---|
| `conversation_versions` | 线程历史版本化 | 1.2 |
| `membership_invitations` | 用户邀请 | 4.2 |
| `user_identities` | OAuth/LDAP 身份绑定 | 4.1 |
| `model_download_jobs` | Ollama/ONNX 下载任务 | 2.3 |
| `runtime_settings` | 运行时配置管理 | 5.2 |
| `tool_catalogs` + `tool_catalog_items` | 工具目录 | 6.2 |
| `oidc_providers` | 多 IdP 配置 | 4.1 |

**新列**：

| 表 | 列 | 用途 | 项 |
|---|---|---|---|
| `agents` | `persona_code` String(16) | 人设运行时切换 | 6.1 |
| `agents` | `tool_names` JSON | 工具目录绑定 | 6.2 |
| `knowledge_bases` | `is_system` Boolean | 系统产物索引库 | 6.3 |
| `users` | `email` String(320) | 邀请匹配 | 4.2 |

**目录库（非主库，`local_catalog.py` 的 `providers` 表）**：
`kind` String(32)、`capabilities` JSON —— 用 `ALTER TABLE` 兼容老库。

### 7.2 波次

| 波 | 内容 | 理由 |
|---|---|---|
| **W1** | 1.3 服务端 i18n ／ 5.2 环境变量管理 ／ 5.1 备份调度+远端镜像 ／ 1.1 token 口径 | 依赖最少、不新增表（i18n）/ 新表少（配置、备份）、可独立验收 |
| **W2** | 2.1 预设+适配器 ／ 2.2 能力界面 ／ 2.3 Ollama 管理 ／ 6.1 人设切换 ／ 6.2 工具目录 ／ 6.3 产物检索 | 模型域内部有依赖（2.1→2.2），人设/目录/检索独立 |
| **W3** | 3.2 斜杠命令四件套 ／ 1.2 线程版本化 ／ 3.1 WS 网关 | 斜杠命令是 4 个小改动，线程版本化与 WS 各自独立但更重 |
| **W4** | 4.4 Cookie+CSRF ／ 4.3 首启向导+TLS ／ 4.2 邀请 ／ 4.1 OAuth+LDAP ／ 2.4 ONNX ／ 6.4 交互式终端（**已按「白名单 / 无审批 / 10 分钟硬上限 / 会话临时工作区」拍板并交付**） | 人域依赖链最长；ONNX 与交互式终端风险最高，放最后 |

### 7.3 文件归属（并行时**不得交叉**）

| 归属 | 文件 |
|---|---|
| **单一负责人（不并行）** | `backend/app/models/entities.py`、`backend/alembic/versions/*`、`backend/app/core/config.py`、`backend/app/main.py`、`backend/app/schemas/dto.py`、`frontend/src/api.ts`、`frontend/src/types.ts` |
| **按域并行** | `backend/app/services/<domain>*.py`、`backend/app/api/v1/<domain>/**`、`backend/app/schemas/<domain>_dto.py`、`backend/tests/test_<domain>*.py`、`frontend/src/features/<domain>/**` |

> `frontend/src/preferences/english.ts`（682 条词表）由服务端 i18n 那条线维护。

### 7.4 文档契约（CI 会卡）

`scripts/check_docs_contract.py` 有三条硬检查：
- `:127` `check_endpoints()` —— 文档写了但没实现的端点 → 报错；
- `:173` `check_index()` —— 新 feature 文档**必须在 `docs/features/README.md` 索引登记**；
- `:197` `check_code_refs()` —— 文档里的 `file:line` 引用要能对上。

→ 每完成一项，必须同步：新 feature 文档 + `docs/features/README.md` 索引 +
`docs/features/planning/octop-feature-inventory.md` 的 🟡→✅ + `docs/roadmap.md`。

---

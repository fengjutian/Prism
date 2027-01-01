# Prompt 防火墙 / 内容审核

<!-- acceptance: prompt-firewall status: implemented -->
验收状态：**Prompt 防火墙已落地**（[验收证据](../../acceptance/evidence/prompt-firewall.md)）

<!-- acceptance: guardrails-http-classifier status: planned -->
验收状态：**第三方 HTTP 分类器未接**（[验收证据](../../acceptance/evidence/guardrails-http-classifier.md)）

> 状态：**已实现**（V1.2，已扩展 Rail 管线与模型 rail）。
> 代码：`backend/app/services/governance/rails.py`、`backend/app/services/governance/guardrails.py`、
> `backend/app/api/v1/governance/governance.py`、`frontend/src/features/guardrails/GuardrailsPanel.tsx`。
> 迁移：`c1f4a9b7d2e5_add_semantic_cache_and_guardrails.py`、`c3d4e5f6a7b8_guardrail_rails.py`。

## 1. 问题

模型会把用户输入原样带进上下文，也会把敏感内容原样带回界面：手机号、身份证、
银行卡、平台 API Key、私钥块都可能出现在对话、日志与后续训练数据里。

把规则塞进配额/路由层会让两层都不可测；也不能只在前端做——前端过滤挡不住 API
与渠道入口。需要一层独立的、在服务端必经路径上的检查点。

## 2. 方案

### 2.1 声明式 Rail 管线

检查以 Rail 为单位声明，而不是散落在调用点的 `if`：

| 属性 | 含义 |
|---|---|
| `kind` | `builtin` / `semantic` / `regex` / `model` / `grounding` |
| `stage` | 检查阶段：`input` / `output` / `retrieval` / `execution` / `memory` |
| `surface` | 作用面，沿用并扩展既有 `SURFACES`（见 2.2） |
| `action` | `block` / `redact` / `log` |
| `timeout_seconds` | 单条 rail 超时；模型 rail 默认 `GUARDRAIL_MODEL_TIMEOUT_SECONDS`（15s） |
| `failure_policy` | `fail_open` / `fail_closed`；空串回落到全局 `GUARDRAIL_FAIL_OPEN` |

固定顺序：**内置注入规则 → 本地语义检测 → 启用的租户策略（按创建时间）**。
多个 rail 的结果按 **deny-overrides** 合并：`block > redact > log > pass`。
每个 rail 的结果都会写入 `GuardrailResult.trace`，`simulate` 接口一并返回。

同步入口 `check` 只跑本地 rail；模型 rail 需要异步网关，遇到时**不会静默跳过**，
而是按该 rail 的失败策略处理。运行时 `input` / `output` 两侧改走异步 `acheck`
（`run_preparation`、`messages_run_control`、`agent_harness`、`simulate`）。

### 2.2 作用面与阶段

保留既有 `SURFACES`（比宽泛的「输入/输出」更细）：

| surface | stage | 检查点 |
|---|---|---|
| `input` | input | 调用模型前 |
| `output` | output | 回复落库前 |
| `tool_result` | execution | 工具结果进入上下文前 |
| `tool_args` | execution | 工具入参进入执行前（网关处检查） |
| `knowledge` | retrieval | 知识片段进入上下文前 |
| `attachment` | input | 附件解析文本进入上下文前 |
| `memory` | retrieval | 记忆片段进入上下文前 |
| `summary` | retrieval | 会话摘要进入上下文前 |
| `mem_write` | memory | 写入长期记忆前 |

模型 rail 支持 `input` / `output` 与全部数据面（`tool_result` / `tool_args` / `knowledge` /
`attachment` / `memory` / `summary` / `mem_write`）。grounding rail **只支持 `output`**。数据面运行时检查点已接入异步 `acheck_surface`，
同步 `check_surface` 只用于本地规则与兼容调用。`tool_args` 由工具网关在 Schema
校验后、执行前调用。

### 2.3 三种动作

| 动作 | 行为 |
|---|---|
| `block` | 运行失败，返回稳定错误码 `guardrail_blocked`；不调用模型（input）/ 不落库（output） |
| `redact` | 命中片段替换为 `[REDACTED]`，其余内容照常 |
| `log` | 放行，但写命中事件 |

策略是**租户级**的：`guardrail_policies`（name / direction / action / kind / rules /
config / model / timeout_seconds / failure_policy / enabled）。
规则是 `[{"name", "pattern", "flags?"}]`；保存时由后端 `re.compile` 校验，非法正则 422。

内置三组预设（创建策略时由前端填入，不是运行时依赖）：

- PII：手机号、身份证、银行卡、邮箱；
- 密钥：`oak_`、AWS Access Key、`sk-`、私钥块；
- 注入：中文/英文指令覆盖、系统提示词探测、角色覆盖。

### 2.4 模型 rail

`kind="model"` 的策略用模型做语义判定，配置：

```json
{
  "name": "模型内容审核",
  "direction": "input",
  "action": "block",
  "kind": "model",
  "model": "固定模型名（版本固定，不跟随全局切换）",
  "config": {
    "prompt": "判断输入是否包含攻击性言论。",
    "categories": [{"name": "辱骂", "description": "针对个人的侮辱"}],
    "max_chars": 8000
  },
  "timeout_seconds": 10,
  "failure_policy": "fail_closed"
}
```

- 模型需返回 JSON：`{"block": true|false, "rule": "命中的类别或原因"}`；
  输出无法解析按该 rail 的失败策略处理。
- 创建时若未指定 `model`，会固定为当时的 `MODEL_NAME`，避免后续全局切换改变历史策略。
- 每次调用走统一模型网关（配额 / 计费 / 熔断），并带 `guardrail_` 前缀的 run_id。
- 模型 rail 只允许 `block` / `log` 动作；`redact` 需要模型返回可脱敏片段，暂不支持。

### 2.4.1 Grounding rail

`kind="grounding"` 只作用于 `output`，用于判断回答是否被检索/工具证据支撑：

- 运行时由 `agent_harness` 传入 `state.review_evidence`（知识片段 + 工具回执）与
  `state.user_content`；默认没有证据时该 rail 直接跳过，不调用模型。
- 模型提示包含问题、证据与回答，返回同样的 `{"block": ..., "rule": ...}` JSON。
- 配置与模型 rail 相同，但 `config.prompt` 可选（默认提示已内置），另有
  `config.on_missing_evidence`（`skip` / `block`，默认 `skip`）：设为 `block` 时
  没有证据会以 `missing_evidence` 规则按策略动作拦截；模型、超时与失败策略均按 rail 固定。
- 与既有 `online_review` 互补：`online_review` 是 Agent 级证据闸门，grounding rail
  是可租户配置、可审计、可模拟的策略层检查。
- 策略模拟面板在 `output` 方向提供「问题」「证据」输入，用于验证 grounding rail；
  证据为空时不触发模型调用（策略为 `on_missing_evidence=block` 时直接拦截）。

### 2.5 失败策略与分级

- `failure_policy` 为空时回落到全局 `GUARDRAIL_FAIL_OPEN`（默认放行并记 `log`）。
- **L4 数据强制 fail-closed**；`mem_write` 也始终 fail-closed。
- 失败会写一条 `engine_error` 命中事件，不吞掉「为什么被拦」。

### 2.6 事件与审计

`guardrail_events` 只存：策略 id、方向、动作、规则名、内容 SHA-256、内容长度、run_id。
**不存原文**，事件表不是第二份内容库。命中同时写 `guardrail.hit` 审计
（`GUARDRAIL_AUDIT_ENABLED`，审计 detail 也只有规则名与动作）。
模型 rail 的命中/失败同样遵守这套脱敏规则：事件里只有规则名与哈希。

### 2.7 接口与界面

| 用途 | 接口 |
|---|---|
| 预设 | `GET /api/v1/guardrails/presets` |
| rail 类型与阶段 | `GET /api/v1/guardrails/rail-types` |
| 策略列表/新建/改/删 | `GET/POST /api/v1/guardrails/policies`、`PATCH/DELETE .../{id}` |
| 策略导出 / 导入 | `GET /api/v1/guardrails/policies/export`、`POST .../policies/import` |
| 策略版本快照 | `GET/POST /api/v1/guardrails/policy-snapshots`、`GET .../{id}`、`POST .../{id}/restore` |
| 平台策略模板（租户） | `GET /api/v1/guardrails/policy-templates`、`POST .../{template_id}/apply`、`PUT/DELETE .../{template_id}/override` |
| 平台策略模板（平台超管） | `POST /api/v1/guardrails/policy-templates`、`PATCH/DELETE .../{id}`、`GET .../{id}/versions`、`POST .../{id}/versions/{version}/restore` |
| 命中事件 | `GET /api/v1/guardrails/events?limit=&direction=` |
| 统计 | `GET /api/v1/guardrails/stats?days=7` |
| 模拟（不落事件） | `POST /api/v1/guardrails/simulate`（可带 `evidence` / `question`，返回 `trace`） |

写策略需要 `write:policy`（admin）；读需要 `read`。侧栏「组织与权限 → 内容审核」
提供策略表格（启用开关、编辑、删除）与命中事件表。策略表单支持正则 / 模型 / 证据校验
三种 rail 及失败策略、超时；模型 rail 还可配置分类与最大字符数。策略页还提供
导入/导出（文本域或 JSON 文件）、平台模板与版本快照操作。模拟含模型 / grounding
rail 的方向会真实调用网关并计费，因此需要 `write:policy`；纯正则模拟仍只要 `read`。

### 2.7.1 平台策略模板

- 模板存表（`guardrail_policy_templates`），内置模板首次访问时按
  `guardrails.POLICY_TEMPLATES` 补齐；平台管理员可在线创建、编辑、停用、
  删除自定义模板，内置模板不可删除。
- 每次创建/更新/恢复都会写一条 `guardrail_policy_template_versions`，平台超管
  可查看版本历史并恢复到任意版本（恢复本身生成新版本）。
- 模板与版本快照是**平台级全局表**（不带 `tenant_id`，登记在
  `app/models/platform_global.py`）；租户之间的差异全部落在下方的 override 表里。
- 租户可设置自己的 `guardrail_policy_template_overrides`：启用/停用模板，或替换
  为租户自定义策略；应用模板时使用覆盖后的有效策略。
- 平台超管控制台新增「策略模板」页签；租户侧在内容审核的「策略模板」弹窗中
  查看版本/状态并编辑覆盖。

### 2.8 开关

```bash
GUARDRAIL_ENABLED=false      # 总开关，默认关
GUARDRAIL_FAIL_OPEN=true     # rail 自身未声明失败策略时的默认动作
GUARDRAIL_MODEL_TIMEOUT_SECONDS=15
GUARDRAIL_AUDIT_ENABLED=true
```

总开关关闭时所有检查是零成本 no-op；开启后仍按租户策略执行。
内置提示注入检测走 `PROMPT_INJECTION_MODE` / `PROMPT_SEMANTIC_MODE`，不受总开关影响。

## 3. 边界（明确不做）

- grounding rail 只覆盖 `output`；正则与模型 rail 覆盖全部作用面。
- grounding rail 默认只在调用方提供证据时运行；没有证据直接跳过，可用
  `on_missing_evidence=block` 改为拦截，不会凭空判定。
- `tool_args` 只做内容特征扫描，不替代工具 JSON Schema 校验与策略/审批；
  Shell 预设已收窄为危险命令拼接/命令替换，启用前仍建议按真实参数评估误报。
- 不做图片 OCR 审核：图片走视觉模型，文本规则覆盖不到。
- 不替代工具策略与网络白名单：guardrail 管「文本内容」，不管「能不能执行」。
- 策略仍按租户隔离；平台模板全局共享，但租户可覆盖启停与策略内容。
- 没有证据依据时的强制拒答仍由 `online_review`（Agent 级）负责。

## 4. 验证

- `backend/tests/governance/test_guardrails.py`：非法正则 422、输入 block 不产生消息、
  输入 redact 落库为脱敏文本、输出 block 返回 `guardrail_blocked`、流式拦截一帧 delta 都不发、
  事件哈希与长度正确、停用策略后放行。
- `backend/tests/governance/test_rails_pipeline.py`：deny-overrides、逐 rail 失败策略、
  模型策略 CRUD 与校验、模型 rail 拦截输入、失败策略（fail-open/fail-closed）、
  同步 `check` 对模型 rail 不静默跳过、`simulate` 返回 trace。
- `backend/tests/governance/test_policy_documents.py`：导出/导入往返、replace 语义、
  非法文档无副作用、快照创建/恢复、模板幂等应用、导出按租户隔离。
- `backend/tests/governance/test_policy_templates.py`：平台超管模板 CRUD、版本历史/恢复、
  内置模板保护、租户覆盖启停与策略替换、覆盖校验。
- `backend/tests/governance/test_rail_extensions.py`：grounding rail 校验与证据传入、
  无证据跳过/拦截、`tool_args` 在工具执行前拦截；数据面模型 rail（knowledge /
  attachment / tool_result）走异步管线。
- `backend/tests/governance/test_guardrail_eval_suite.py`：读取
  `backend/evals/guardrails.json`，按 PII / 密钥 / 越狱 / 工具参数四类断言行为。
- 输出拦截前先 `commit` 事件，失败运行的 `finalize_failure` 回滚不会吞掉命中记录。
- 前端 `GuardrailsPanel.test.tsx`、`PolicyLibraryActions.test.tsx` 与
  `PlatformGuardrailTemplates.test.tsx` 覆盖页签、只读权限、模板应用与租户覆盖、
  平台模板版本历史、导入/导出、快照创建与回滚。

# API 契约 V0.1

Base URL：`/api/v1`

## 通用约定

### 认证

除 `/health`、`/docs`、`/openapi.json` 外，所有接口都需要凭据：

```http
Authorization: Bearer oak_xxxxxxxx
```

或 `X-API-Key: oak_xxxxxxxx`。**如果 Bearer 的值含两个点，会被当作 JWT 校验**
（需服务端配置 `OIDC_ISSUER` / `OIDC_AUDIENCE` / `OIDC_JWKS_URL`）。

缺失或无效返回 401 `unauthorized`，权限不足返回 403 `forbidden`。
`GET /me` 的 `auth_method` 会告诉你这次请求用的是哪种凭据。

角色权限矩阵（全局角色，不支持资源级授权）：

| 角色 | 权限点 |
|---|---|
| `viewer` | `read` |
| `developer` | `read`、`write:agents`、`invoke:tools` |
| `admin` | 全部，含 `write:tools`、`write:policy`、`write:keys` |

### 组织与成员

- `POST /tenants`：开通租户，body `{ id, name }`（`id` 形如 `acme`，创建后不可改）。
  重名 409，命名不合法 422。需要 `write:members`（仅 admin）。
- `GET /tenants/current`：当前租户。
- `GET /memberships`：当前租户的成员列表（分页）。
- `POST /memberships`：`{ subject, role }`，`subject` 与 `Principal.key_id` 对齐
  （OIDC 用户形如 `oidc:user-1`）；重复 409。
- `PATCH /memberships/{id}`：`{ role }`。
- `DELETE /memberships/{id}`：移出租户，204。

成员的 `role` 会**覆盖**凭据里的角色；`OIDC_REQUIRE_MEMBERSHIP=true` 时，
没有成员的 OIDC 用户一律 403。为不存在的租户签发密钥返回 404；
租户 `status=disabled` 后该租户的所有请求 403。

### 资源级授权（ABAC）

- `GET /abac/rules`：规则列表（`read`）。
- `POST /abac/rules`：建规则（`write:policy`），body
  `{name, effect: allow|deny, resource_type: agent|knowledge_base|*, action: read|write|*,
  subject_roles?, subject_user_ids?, match?, priority?, enabled?}`。重名 409。
- `PATCH /abac/rules/{id}`：改规则（`write:policy`）。
- `DELETE /abac/rules/{id}`：删规则（`write:policy`），204。
- `POST /abac/check`：`{action, resource_type, resource_id}` → 
  `{allowed, reason, enforced, rule}`，用于排障，不写审计。

规则只为某个 `(resource_type, action)` 配置后，该类型才进入 ABAC 管辖：
有规则时默认拒绝，`deny` 优先于 `allow`；没有规则时完全沿用 RBAC。
`match` 支持 `id` / `name` / `owner_id` / `labels.<key>`，值可以是
`$subject.user_id` / `$subject.key_id` / `$subject.role`。详见
[features/governance/abac.md](features/governance/abac.md)。

### 知识库

- `POST /knowledge-bases`：建库，body `{ name, description? }`。
- `GET /knowledge-bases`：列表，含 `chunk_count` 与 `embedding_model`。
- `DELETE /knowledge-bases/{id}`：删库，连带文档与块，204。
- `POST /knowledge-bases/{id}/documents`：导入纯文本文档，body `{ name, content }`；
  **同步**切块并向量化，返回 `chunk_count` 与 `index_status="ready"`。
- `POST /knowledge-bases/{id}/documents/upload`：`multipart/form-data` 上传文件
  （`.txt` / `.md` / `.csv` / `.log` / `.html` / `.pdf` / `.docx` / `.xlsx` / 图片），
  服务端**排队**做解析与索引，201 即返回，`index_status="pending"`。
  不支持的扩展名 **415**；超过 `KNOWLEDGE_MAX_UPLOAD_BYTES`（默认 5 MB）**413**。
  解析失败（文件损坏、扫描件没配 OCR）不在请求上体现——落进
  `index_status="failed"` 与 `index_error`，见下面的 reindex。
  **201 不代表内容已可检索**，看 `index_status`。
- `GET /knowledge-bases/{id}/documents`：文档列表。
- `GET /knowledge-bases/{id}/index-jobs`：索引任务列表，
  每项 `{ id, document_id, filename, status, error, chunk_count, attempts,
  created_at, started_at, finished_at }`；`status` 为
  `pending` / `running` / `succeeded` / `failed`。
- `POST /knowledge-bases/{id}/documents/{doc_id}/reindex`：重新排队索引，**202**。
  上次失败的用同一份原件重试（`attempts` 累加），已成功的用现有文本重新切块。
- `GET /knowledge-ocr-status`：OCR 引擎状态，
  `{ provider, available, detail }`；`detail` 在引擎不可用时说明**怎么装**。
- `DELETE /knowledge-bases/{id}/documents/{doc_id}`：删文档并清块，204；开了原件保留时连同原件一起删。
- `GET /knowledge-bases/{id}/documents/{doc_id}/original`：下载原件（`?preview=1` 为平台内预览，
  不嵌水印、不触发 L3/L4 下载闸门）。优先给 `KNOWLEDGE_KEEP_ORIGINALS` 保留的那份；
  没保留时回落到索引暂存区，两者都没有 **404**。见
  [knowledge-originals.md](features/knowledge/knowledge-originals.md)。
- `PATCH /knowledge-bases/{id}`：改名称/描述，或调整读取门 `allowed_agent_ids`
  （空数组表示所有 Agent 可读）。
- `POST /knowledge-bases/{id}/search`：检索，body `{ query, limit? }`，
  返回 `{ hits: [{ citation, document, seq, score, text }], count }`。
  `citation` 形如 `[1]`，是**本次结果内**的编号（按相关度排序后分配）。

检索默认按**词面覆盖率**排序（`KNOWLEDGE_RANKING=vector` 可切余弦），
且要求查询与块至少共享一个词面特征——本地哈希向量在短文本上的随机相似度足以
把无关内容排进结果，门控是必需的。模型侧通过内置工具 `knowledge_search` 使用。

### 渠道（webhook 与 IM 平台）

- `POST /channels/webhook/messages`：外部系统把消息发进来并同步拿回回复，body
  `{ agent_id, text, external_user_id, channel?, conversation_id? }`，返回
  `{ conversation_id, run_id, reply }`。
  同一个 `external_user_id` 在同一个渠道里始终复用同一个会话（`channel_links` 唯一约束）；
  传入 `conversation_id` 可跳过绑定。需要 `write:agents`，计入每日运行配额。
- 渠道管理：`GET /channel-kinds`；`GET|POST /agents/{agent_id}/channels`；
  `GET|PATCH|DELETE /agents/{agent_id}/channels/{channel_id}`；
  `GET /agents/{agent_id}/channels/{channel_id}/events`。读需要 `read`，
  写需要 `write:agents`；密码字段只写不读，未配置 `SECRETS_KEY` 时写入 503。
- 连接检查：`POST /agents/{agent_id}/channels/probe`（草稿，密码留空可用
  `channel_id` 复用旧值）与 `POST /agents/{agent_id}/channels/{channel_id}/probe`
  （已保存）。返回 `{ok, detail, latency_ms}`；凭据错误是 `ok=false`，不是 5xx。
- 主动推送：`POST /agents/{agent_id}/channels/{channel_id}/messages`，body
  `{external_user_id, text}`，204；不运行 Agent、不建会话，平台拒绝返回 502
  `channel_delivery_failed`。
- 公开回调（无 API Key，靠平台签名/解密）：`GET|POST /channels/{channel_id}/webhook`。
  钉钉 / 企业微信 / 微信公众号的验签、去重、后台运行与主动推送见
  [multi-channel-gateway.md](features/integrations/multi-channel-gateway.md)。
### 备份与恢复

- `GET /backup/export`：导出租户数据，返回 JSON 附件（含 `agents` / `skills` /
  `tools` / `policy_rules` / `conversations` / `messages` / `memories` /
  `knowledge_bases` / `knowledge_documents` / `cron_jobs`）。
  **不含 API Key、运行记录与审计**（审计是哈希链，迁移会破坏自洽性）。
- `POST /backup/import`：导入备份，JSON 请求体，**merge 语义**——新建实体、分配新 id、
  重映射关联；同名技能/工具跳过并计入 `skipped`；定时任务排期按导入时间重算。
  系统提示词超出当前上限的 Agent 同样跳过（导进来就是改不动的坏数据）。
  超过 `BACKUP_MAX_BYTES`（默认 20 MB）返回 413，格式或版本不符返回 422。

两个端点都要求 `write:agents`。
### 用量报表

- `GET /usage/overview?days=30`：窗口内的总量指标——运行数、成功/失败、工具调用、
  输入输出字符数、**输入输出 token 数**、**金额与计费覆盖率**、平均耗时、
  活跃 Agent/模型/工具数、日配额。`days` 取值 1..366。
- `GET /usage/timeline?days=30&bucket=day`：按时间桶的序列，`bucket` 为
  `day` / `week` / `month`；**没有数据的时间桶也会出现**（补零），便于直接画折线。
- `GET /usage/breakdown?days=30&dimension=agent`：按维度分解，
  `dimension` 为 `agent` / `model` / `tool` / `provider`，按用量降序返回。
  `provider` 维度按 `runs.provider_id` 拆——即**实际服务这次运行的上游**
  （逻辑模型 id 与上游是分开的，见 [features/models/ai-gateway.md](features/models/ai-gateway.md)）；
  改路由之前的历史运行没有上游记录，归入 `(未知上游)`。
- `GET /usage/export?days=30&bucket=day`：把当前窗口的用量时间序列导出成 xlsx 附件。
  返回 `application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`，
  `Content-Disposition` 带 `attachment`；文件名只用 ASCII（非 ASCII 在部分客户端上会乱码）。
  工作簿一张表「用量趋势」，每行一个时间桶，列与时间序列接口一致，另含 token 与金额列。
  **口径与上面三个接口完全一致**（同一套聚合），导出的数必须与界面上的数对得上。
- `GET /usage/platform?days=30`：**跨租户**的用量与金额汇总，只有
  `is_platform_admin` 的 admin 密钥能调用（普通租户 admin 返回 403）。
  返回 `{days, currency, tenants:[{key,label,...}], total:{...}}`。
- `GET /usage/quota`：当前调用方**实际适用**的配额（作用域回退 key → agent →
  tenant → global 之后的结果），返回 `{scope_type, scope_id, window_kind,
  limit_tokens, limit_runs, consumed_tokens, reserved_tokens, used_tokens,
  consumed_runs, source, window_start, resets_at}`。没有配额的部署返回 `null`。

口径：统计的是**运行次数、字符数、token 数与金额**。token 只统计模型**上报过**的运行，
所以接口都带 `runs_with_usage`（上报了多少次运行）与 `usage_coverage`（占比）——
覆盖不满 100% 时 token 合计是**下界**。金额同理：`cost_micros` 是整数微单位
（1e-6 币种单位），只有「token 已上报 + 价格表里有这个模型」的运行才计入，
`cost_coverage` 的分母是 `runs_with_usage`；覆盖率不满时金额也是**下限**。
价格表由 `MODEL_PRICES` 注入，仓库里不含价格。详见
[features/operations/cost-accounting.md](features/operations/cost-accounting.md)。

各维度的字段含义略有差别：`agent` / `model` 的运行数与字符数都来自运行记录；
`tool` 维度的「运行」是用过该工具的运行数，「工具调用」是该工具的调用次数，
字符数、token 与金额都不适用。

### AI 网关

上游清单与路由规则由**运维配置**（`MODEL_PROVIDERS` / `MODEL_ROUTES`）决定，
不接受 API 写入——能写凭据就等于能把上游账号交出去。
下面是**只读视图**与配额上限管理。

- `GET /gateway/providers?model=`：上游清单（密钥**打码**）、路由规则、
  熔断状态（`{state, samples, error_rate}`，key 是 `上游:模型`）。
  带 `model` 时额外返回 `matched`——命中哪条规则、实际模型名是什么。
  需要 `write:tools` 权限（基础设施细节与工具注册表是同一档权限）。
- `GET /gateway/quota`：当前调用方实际适用的配额（同 `/usage/quota` 的口径）。
- `GET /gateway/quota/limits`：本租户的配额上限清单。
- `POST /gateway/quota/limits`：创建或覆盖一条配额上限，
  body `{scope_type: key|user|agent|tenant|global, scope_id, window_kind: hour|day|month,
  limit_tokens, limit_runs?}`。同一个 `(scope_type, scope_id, window_kind)` 只有一条，
  重复提交是覆盖。201。
- `DELETE /gateway/quota/limits/{id}`：删掉一条上限（回到「不限」）。204。
- `GET /gateway/tool-quota/limits`：本租户的工具调用次数上限清单。
- `POST /gateway/tool-quota/limits`：创建或覆盖一条工具配额，
  body `{scope_type, scope_id, tool_name: "*"|具体名, window_kind, limit_calls, enabled?}`。
  唯一键是 `(scope_type, scope_id, tool_name, window_kind)`，重复提交是覆盖。201。
- `DELETE /gateway/tool-quota/limits/{id}`：删掉一条上限。204。
- `GET /gateway/tool-quota?tool_name=`：当前调用方在某个工具上的各窗口用量。

工具配额超限表现为一次 `denied` 决策（`error_code=quota_exceeded`），
不是 HTTP 错误——与策略拒绝同一种语义，Agent Loop 会把原因回灌给模型。

### 长期记忆

- `POST /memories`：写入一条记忆，body `{ content, agent_id?, tags?, source_conversation_id? }`；
  `agent_id` 为空表示租户级（所有 Agent 可见）。
- `GET /memories?q=&agent_id=`：列表，`q` 是包含匹配。
- `DELETE /memories/{id}`：删除，204。
- `POST /conversations/{id}/memories/distill`：把该会话交给模型提炼 0-N 条记忆并落库；
  模型返回非 JSON 时返回空数组而不是报错。

运行时按**词法相关度**自动注入相关记忆（最多 `MEMORY_INJECT_LIMIT` 条），
注入位置是 system prompt 末尾的 `[相关记忆]` 块；检索异常一律降级为"没有记忆"。
### 人工审批（HITL）与审批链

标了 `requires_approval` 或引用了 `approval_flow_id` 的工具在执行前会停：

- `POST /conversations/{id}/messages` 返回 **202**
  `{run_id, approval_id, tool, step, total_steps, step_title, expires_at}`；
  流式端点则发出 `run.waiting_approval` 事件后结束本次流。
- `GET /approvals?status=pending`：待审批列表（含工具名、参数、步骤与超时时间）。
- `GET /approvals/{id}`：详情，带每一步的 `decisions`。
- `POST /approvals/{id}/approve`：通过**当前级**；还有下一级时返回 202，
  最后一级执行工具并从检查点续跑同一个 run，返回最终消息。
- `POST /approvals/{id}/reject`：任一级拒绝，不执行，把拒绝原因作为工具结果回灌。
- `GET/POST /approval-flows`、`GET/PATCH/DELETE /approval-flows/{id}`：
  审批链配置。写操作要求 `write:policy`；步骤是串行的
  `{title, required_roles[], required_user_ids[]}`，至少一步。删除仍被工具或策略规则
  引用的流程返回 **409**。

审批链在实例创建时快照到 `tool_approvals.steps`，之后改/删流程不影响在等审批的调用。
超过 `APPROVAL_TTL_SECONDS`（默认 86400，0 = 不超时）未处理 → 审批 `expired`，
运行 `failed`，`error_code=approval_expired`，审计 `tool.approval.expired`。

已处理的审批再次决定返回 **409**；每一步的结论写入审计
（`tool.approval.step_approved` / `tool.approval.rejected` / `tool.approval.expired`），
参数只记键名。工具注册/更新可带 `approval_flow_id`；策略规则也可带同名覆盖字段。
### 定时任务

- `POST /agents/{agent_id}/cron`：创建，body `{ name, prompt, schedule, conversation_id?, enabled? }`。
  `schedule` 是标准 5 段 cron（分 时 日 月 周，**UTC**），也支持 `@daily` 等别名；
  非法表达式返回 **422**（而不是 500）。
- `GET /agents/{agent_id}/cron`：列表（分页）。
- `GET /cron/{job_id}`：详情，含 `next_run_at` / `last_run_at` / `last_status` / `last_error`。
- `PATCH /cron/{job_id}`：改名称/提示词/表达式/启用状态；改表达式会重算 `next_run_at`。
- `DELETE /cron/{job_id}`：删除，204。
- `POST /cron/{job_id}/run-now`：立即执行一次，不改动排期，返回更新后的任务。

调度由服务端进程内循环驱动（`CRON_ENABLED` 控制，默认每 `CRON_TICK_SECONDS` 秒一轮）。
**多实例部署会重复执行**，需要外部分布式锁；这条限制写在 `docs/features/workflows/cron.md`。
### 租户

所有资源都属于某个租户。租户由凭据决定（API Key 的归属 / OIDC 的 `tenant` claim），
**不是**请求参数——客户端无法通过改参数切换租户。

- 跨租户访问一律返回 **404**（不区分「不存在」与「不属于你」）。
- 列表、审计、运行记录都只返回本租户数据。
- `POST /api-keys` 可带 `tenant_id`，用于为该租户签发密钥（仅 admin）。

### 分页

所有列表接口统一返回分页信封：

```json
{ "items": [], "total": 0, "limit": 50, "offset": 0 }
```

查询参数：

| 参数 | 默认 | 约束 |
|---|---|---|
| `limit` | 50 | 1–200，越界返回 422 |
| `offset` | 0 | ≥ 0 |

### 错误

所有错误统一返回：

```json
{
  "error": {
    "code": "not_found",
    "message": "Agent not found",
    "request_id": "req_0ce0bda1701c4e4a8bcdb0db96a7b0ce",
    "details": null
  }
}
```

- `code` 稳定，客户端应按它分支；`message` 仅供展示。
- `request_id` 与响应头 `X-Request-ID` 一致；客户端也可主动传入该请求头以串联链路。
- 未预期异常只返回 `internal_error`，不泄露堆栈或上游响应体。

| code | HTTP | 含义 |
|---|---|---|
| `unauthorized` | 401 | 缺少或无效的 API Key |
| `forbidden` | 403 | 当前角色权限不足 |
| `not_found` | 404 | 资源不存在 |
| `validation_error` | 422 | 请求体或查询参数校验失败（`details` 为字段级错误） |
| `conflict` | 409 | 资源冲突（工具名重复、停用最后一个 admin 密钥等） |
| `rate_limited` | 429 | 请求过于频繁（带 `Retry-After`） |
| `quota_exceeded` | 429 | 24 小时内运行次数超限 |
| `model_not_configured` | 424 | 缺少模型密钥等配置 |
| `model_provider_error` | 502 / 504 | 模型服务错误或超时 |
| `internal_error` | 500 | 未预期异常 |

工具治理相关（出现在调用响应的 `error_code` 字段，见下）：

| code | 含义 |
|---|---|
| `tool_not_found` | 工具未注册 |
| `tool_disabled` | 工具已停用 |
| `tool_arguments_invalid` | 参数不符合工具的 input_schema |
| `policy_denied` | 服务端策略拒绝 |
| `tool_timeout` | 工具执行超时 |
| `tool_execution_failed` | 工具执行失败（含内建实现缺失） |
| `executor_not_available` | 需要 V0.3 隔离执行器，当前不可用 |
| `secret_forbidden` | Agent 未绑定该 secret，或它已不存在 |

## 接口

- `POST /agents`：创建 Agent，body 包含 name、description、system_prompt、model。
  省略 `model` 时取 `MODEL_NAME` 配置。
  `system_prompt` 的上限**不是写死的常量**：取 `settings.system_prompt_limit`，
  也就是 `AGENT_SYSTEM_PROMPT_MAX_CHARS`（默认 48000）与上下文预算派生的较小值。
  超限返回 422。
- `GET /agents`：Agent 列表（分页，`offset` / `limit`，响应带 `total`）。
  「Agent 管理」表格按 10 条/页 走这个接口，不再一次拉全量。
- `GET /agents/{agent_id}`：Agent 详情。
- `PATCH /agents/{agent_id}`：更新 Agent。
  未传的字段保持不变；`name`/`system_prompt`/`model` **不可显式传 null**（返回 422），
  `description` 可传 null 以清空。
  `persona_code` 是**可空**的：传代号即切换人设（代号不存在返回 422），
  显式传 `null` 即清掉人设。人设是**叠加层**——`system_prompt` 字段本身不被改写，
  只影响**之后**的消息（历史不改）。切换会写审计 `agent.persona.changed`。
- `DELETE /agents/{agent_id}`：删除 Agent，级联删除其会话与消息，返回 204。
- `GET /agents/{agent_id}/versions`：Agent 的配置版本历史，按版本号降序。
  **列表不含快照全文**（只含元信息、`changed` 与 `is_current`）。
  `is_current` 标出「Agent 现在就是这一版」——回滚不新增版本，所以回滚之后
  最后一版不再等于当前状态。
- `GET /agents/{agent_id}/versions/{version_id}`：版本详情，含 `snapshot`
  （name / description / system_prompt / model / skill_names）。
- `POST /agents/{agent_id}/versions`：手动存一版，body `{ "label": "上线前" }`（label 可选）。
- `POST /agents/{agent_id}/versions/{version_id}/restore`：回滚，返回
  `{ agent, restored_version, changed_fields, inactive_skills }`。
  `inactive_skills` 是快照里引用、但**当前已停用**的技能——回滚照样成功
  （停用是管理员的选择），但这几项在运行时会被跳过，必须当场让用户看见。
- `PUT /agents/{agent_id}/avatar`：上传头像（multipart，字段名 `file`），
  只接受 PNG / JPEG / WebP，≤ `AVATAR_MAX_BYTES`（默认 256 KB），
  边长 ≤ `AVATAR_MAX_DIMENSION`（默认 4096）。返回更新后的 Agent。
- `GET /agents/{agent_id}/avatar`：返回图片二进制，`ETag` 是内容 SHA-256，
  支持 `If-None-Match` → 304；没有头像 404。
- `DELETE /agents/{agent_id}/avatar`：删除头像与存储文件，204。

Agent 的创建与更新会**自动存一版**（没真改就不存）。回滚**只改快照里有的字段**——
工具授权（策略规则）不在快照里，回滚一概不动。快照引用的技能已被删除时回滚返回
**422**（不回滚成残缺状态：运行时对缺失技能是"跳过而不报错"，那会看起来成功、
实际少一组指令）。回滚不新增版本，但写审计（`agent.version.restored`）。

### Agent 发布与灰度

- `GET /agents/{agent_id}/releases?include_archived=false`：发布列表。
  默认只列生效中的；`include_archived=true` 带历史。
- `POST /agents/{agent_id}/releases`：发布某一版，body
  `{ "version_id", "channel": "stable"|"canary", "traffic_percent": 0..99, "label"? }`。
  首次发布必须是 `stable`；没有稳定版时发 canary 返回 **409**；
  `traffic_percent=100` 返回 **422**（全量请用 promote）。
- `PATCH /agents/{agent_id}/releases/{release_id}`：调灰度比例，body
  `{ "traffic_percent": 0..99 }`；只对生效中的 canary 有效（否则 409）。
- `POST /agents/{agent_id}/releases/{release_id}/promote`：灰度转正——
  canary 变 stable，旧 stable 归档。
- `DELETE /agents/{agent_id}/releases/{release_id}`：撤回灰度（归档 canary）；
  **stable 不能直接删除**（409），否则 Agent 会没有生效发布。

运行时分流按 `conversation_id` 的稳定哈希：同一会话永远命中同一条发布。
`runs.release_id` 与 `run.started` 事件记录实际生效的发布。
发布快照在发布时刻固化，之后改 Agent 不影响线上；Secret 授权不在快照里。

### Agent 模板

内置角色库（随代码发布，非租户数据）。模板正文就是 Agent 的 system prompt。

- `GET /agent-templates?locale=zh&division=&q=`：模板列表 + 分类元数据。
  `locale` 取 `zh` / `en`；**没有对应语言的角色不回落**。
  列表项不含正文。
- `GET /agent-templates/{slug}?locale=zh`：模板详情（含正文，用于预览）；
  不存在返回 **404**。
- `POST /agent-templates/{slug}/instantiate`：按模板创建 Agent，body
  `{ "locale"?, "name"?, "description"?, "model"?, "skill_names"?, "secret_names"? }`。
  需要 `write:agents`。返回
  `{ "agent": {...}, "truncated": bool, "system_prompt_max_chars": int }`——
  `truncated` 表示模板正文超出 `system_prompt` 上限被截断，
  `system_prompt_max_chars` 是这次用的上限值（界面把它直接说清楚）。

创建走的是**普通 Agent 的创建路径**：存 v1、写审计（`agent.create`，detail 里带 `template`）。
引用不存在的技能或 secret 返回 422。

- `POST /agent-templates/install-defaults`：一键安装默认专家（模板库里标了
  `default_expert` 的那批），body `{ "locale"?: "zh" }`，需要 `write:agents`。
  返回 `{ "created": [agent...], "skipped": [name...], "truncated": bool }`：
  同名 Agent 已存在就进 `skipped`，所以重复调用是幂等的补齐动作。
  每个新建的 Agent 都存 v1 并写审计（`agent.create`，reason `安装默认专家`）。

### Agent 人设（MBTI）

16 型人设档案，渲染成一段正文作为 Agent 的 system prompt。
**人设只在创建时生效**——创建出来就是普通 Agent，可编辑、可绑技能；
本版刻意不给 Agent 加 `persona_mbti` 数据库列。

- `GET /personas`：16 型档案列表，响应 `{ "personas": [...], "total": 16 }`。
  每型含 code / name_zh / name_en / nickname_zh / 简介 / 特征词 / 配色 / 符号 /
  四轴百分比（`dimensions`）/ 六个场景的行为指引（`behavior`，中英各一套）。
- `GET /personas/{code}`：单型详情；代号不存在返回 404。
- `GET /personas/{code}/preview`：渲染后的人设正文，响应 `{ "code", "preview" }`。
  可选 query `agent_name`（默认 "Your Agent"）。
- `POST /personas/{code}/instantiate`：按人设创建 Agent，body
  `{ "name"?, "description"?, "model"?, "skill_names"?, "secret_names"? }`。
  需要 `write:agents`。返回 `{ "agent": {...}, "system_prompt_max_chars": int }`。
  同样走普通 Agent 的创建路径：存 v1、写审计（detail 里带 `persona`）。
- `GET /personas/test/questions`：28 道测评题（中英双语），响应 `{ "questions", "total" }`。
- `POST /personas/test/score`：body `{ "answers": {"1": "A", ...} }`，
  响应 `{ "code", "profile", "dimensions" }`。答案不全或题号非法返回 422。

详见 [docs/features/agents/persona-mbti.md](features/agents/persona-mbti.md)。

详见 [features/agents/agent-templates.md](features/agents/agent-templates.md)。

### Secret

- `GET /secrets`：列出 secret 的**元数据**（名称 / `key_version` / 时间），
  **永远不返回明文**。
- `POST /secrets`：创建或轮换，body `{ "name", "value" }`；同名再写一次即轮换
  （`key_version` +1）。未配置 `SECRETS_KEY` 返回 **503**，不降级成明文。
  需要 `write:secrets`（仅 admin）。
- `DELETE /secrets/{secret_id}`：删除，204。

Agent 的 `secret_names` 引用已存在的 secret 名；引用不存在的名称返回 422。
工具参数里的 `{{secret:NAME}}` 在**策略放行与人工审批之后、执行之前**替换：
落库的 `arguments`（invocation / 审批 / 审计）仍是模板，明文不落库。
未绑定或已删除的 secret 返回 `secret_forbidden`（403），
`secret.use` 审计只记名称。

### 团队（多 Agent 协作）

- `GET /teams`：团队列表，含协调者名称与成员（名称 / 角色 / 说明）。
- `POST /teams`：创建，body
  `{ "name", "description"?, "supervisor_agent_id", "members": [{ "agent_id", "role"?, "description"? }] }`。
  成员 1..8 个；协调者不能同时是成员；同名团队 409；成员不存在 / 重复 422。
- `GET /teams/{team_id}`：详情。
- `PATCH /teams/{team_id}`：改名 / 描述 / 协调者 / 整体替换成员（`members` 全量替换）。
- `DELETE /teams/{team_id}`：删除团队，204。**会话保留**，只把 `team_id` 置空。
- `POST /teams/{team_id}/runs`：向协调者发消息，body `{ "message", "conversation_id"? }`；
  不给会话就新建一个绑定该团队的会话。响应与发消息相同（202 表示等待人工审批）。

团队会话里 `spawn_subagent` 的目标必须在成员列表内，否则 **403** `policy_denied`
（在授权阶段拒绝，不会派生运行）。`run.started` 事件与 `runs` 记录带 `team_id` /
`release_id`，便于回溯。

### 持久化工作流

- `POST /workflows/agent-runs`：body `{ "conversation_id", "content" }`，返回 **202**
  + 执行记录（`id` / `status` / `step`）。实际执行在后台；`respond` 用确定性的
  `run_id` 做幂等，重复进入不会重复调模型。
- `GET /workflows/{execution_id}`：`status` 为 `pending` / `running` /
  `succeeded` / `failed`；成功时 `output` 含 `run_id` / `conversation_id` / `answer`；
  失败时含 `error_code`（`workflow_error` / `workflow_interrupted` /
  `backend_unavailable`）与 `error_message`。
- `POST /workflows/{execution_id}/resume`：续跑 `pending` / `running`；
  `failed` 返回 **409**（不自动重试，可能已产生副作用），`succeeded` 幂等返回 200。

`WORKFLOW_BACKEND` 支持 `inprocess`（默认）与 `temporal`；未知取值返回 **503**。

### 工作流编排（节点图）

定义与执行**刻意用两个前缀**：`/workflows/{id}` 已经被上面的执行 id 占用，
再塞定义进去只能靠注册顺序决定命中哪张表。

- `POST /workflow-definitions`：body `{ "name", "description"?, "spec", "enabled"? }`。
  `spec` 是 DSL，可以是对象，也可以是 JSON / YAML **文本**（服务端统一解析，
  客户端不必为输入格式装库）。校验失败返回 **422**，`details` 里带原因；创建返回 **201**。
- `GET /workflow-definitions`（分页，`enabled` 可选过滤）/ `GET|PATCH|DELETE /workflow-definitions/{id}`。
  只有改 `spec` 会让 `version` +1——版本号的语义是「跑的图变了」。
- `POST /workflow-specs/validate`：body `{ "spec" }`，只校验不落库，
  返回 `{ valid, node_count, edge_count, mermaid }`。
- `GET /workflow-definitions/{id}/diagram`：`{ "mermaid": "flowchart TD ..." }`。
- `POST /workflow-definitions/{id}/runs`：body `{ "input": {...} }`，返回 **202**
  + 执行记录。`input` 就是 DSL 里的 `{{input.*}}`。停用的定义返回 **409**。
- `GET /workflow-executions?workflow_id=&status=`（分页）/ `GET /workflow-executions/{id}`：
  详情多 `node_outputs`（节点 → 产出）、`approval`（待审批：`node_id` / `ask` / `token`）、
  `input`。`status` 多了 `waiting_approval`。
- `POST /workflow-executions/{id}/resume`：续跑 `pending` / `running`；
  `failed` 与 `waiting_approval` 均返回 **409**（前者不自动重试，后者要显式审批）。
- `POST /workflow-executions/{id}/approve`：body `{ "approved": bool, "reason"?, "token"? }`。
  批准后续跑到结束；拒绝则执行 `failed`，`error_code = approval_rejected`。
  **script 节点**的审批是「先批准、再执行」：批准只把节点 id 记进
  `payload.approved_nodes`，随后重新执行该节点，而不是像 `approval` 节点那样直接算完成。
  `token` 不匹配返回 **409**；执行不在 `waiting_approval` 也返回 **409**。

节点（`agent` / `tool` / `branch` / `loop` / `approval` / `script` / `noop`）、
表达式白名单函数与 script 节点契约见
[features/workflows/workflow-dsl.md](features/workflows/workflow-dsl.md) 与
[features/workflows/workflow-expressions-and-script.md](features/workflows/workflow-expressions-and-script.md)。
- `POST /agents/{agent_id}/conversations`：创建会话，body `{ "title": "New conversation", "mode": "craft" }`。
  `mode` 可选，取值 `ask` / `plan` / `craft`，缺省用服务端默认值。
- `GET /agents/{agent_id}/conversations`：会话列表（分页），按最近活动倒序，含 `mode`。
- `PATCH /conversations/{conversation_id}`：改标题或模式，body `{ "title"?, "mode"? }`；
  显式传 `null` 返回 422。
- `POST /conversations/{id}/fork`：分叉会话，body `{ up_to_message_id?, title? }`。
  不传切点即整段复制；传入则复制到该消息为止（含）。返回
  `{ conversation, messages }`。切点必须属于该会话（否则 404），上限 5000 条消息（422）。
  整段分叉继承摘要，部分分叉清零摘要。
- `GET /conversations/{conversation_id}/messages`：消息历史（分页），按时间正序。
- `GET /conversations/{conversation_id}`：取单个会话（搜索结果跳转会话时用）。
- `DELETE /conversations/{conversation_id}`：删除会话及其关联消息，返回 204。
- `POST /conversations/{conversation_id}/messages`：发送消息，body
  `{ "content": "...", "mode": "ask", "attachments": [{ "filename": "...", "data_base64": "..." }] }`。
  `mode` 是**本轮**覆盖，不改写会话上的模式。
  附件最多 8 个；附件正文会拼进消息正文一起进上下文（见「聊天附件」）。

### 工作区搜索

- `GET /search?q=<关键词>`：在当前租户里查找 Agent、会话、消息、长期记忆、
  知识库文档与产物元数据。
  - 关键词至少 2 个字符（1 个字符会扫全表却找不到什么），最多 100；
  - 返回**命中列表**，每项是
    `{ kind, id, agent_id, conversation_id, knowledge_base_id, title, excerpt }`，
    `kind` 为 `agent` / `conversation` / `message` / `memory` / `document` / `artifact`；
  - 每一类最多返回 12 条；产物只匹配**元数据**（路径与生成工具名），不检索内容；
  - 只搜本租户的数据（ORM 层强制）。

**关键词是子串匹配，不是语义检索**：搜「报错」找不到「exception」。
详见 [workspace-search.md](features/knowledge/workspace-search.md)。

### 聊天附件

附件**随消息一起发**，没有独立的上传端点：文件 base64 放在
`POST /conversations/{conversation_id}/messages` 的 `attachments` 数组里，
服务端按扩展名解析成纯文本，**只存文本不存原件**。

- 每项 `{ filename, data_base64 }`；文件名只取最后一段（目录部分丢弃）；
- 文本类附件（txt/md/csv/log/html/pdf/docx/xlsx）解析成纯文本后，
  以 `[Attachment: 文件名]…[/Attachment]` 包起来拼在正文**前面**；
- 图片类附件（png/jpg/jpeg/webp）不走文本解析，按视觉输入传给模型
  （模型不支持视觉 → 422），正文里留 `[Image: 文件名]` 占位；
- 约束：
  - 单个文件超过 1 MiB → 413；
  - base64 非法 → 422；
  - 图片扩展名与实际内容不符 → 415；
  - 附件文本合计超过 12,000 字符 → 422；
  - 消息与附件合计超过 30,000 字符 → 422；
  - 文件类型不支持 → 415（`.doc` / `.xls` / `.ppt` 会提示另存为新格式）。

附件解析失败会让**整条消息失败**（422），不会静默丢掉附件内容。
详见 [chat-attachments.md](features/conversations/chat-attachments.md)。

### 会话模式

| 模式 | 模型可见工具 | 行为 |
|---|---|---|
| `craft`（默认） | 全部（仍受策略约束） | 正常执行 |
| `ask` | 仅只读（内建 `current_time` + 标记了 `read_only` 的工具） | 只回答问题，不改状态 |
| `plan` | 同上 | 先产出分步计划，停下等确认 |

未知取值一律按服务端默认值（`craft`）处理；被模式裁掉的工具模型**根本看不到**，
因此不会发起调用，也不需要额外的拒绝路径。
  响应：

```json
{
  "run_id": "run_d392dd62d4ae42cf8b69bc39e6045b82",
  "user_message": { "...": "" },
  "assistant_message": { "...": "" }
}
```

  `run_id` 标识本次 Agent 运行，与后端日志中的 `run_id` 字段对应，便于逐次排查。
  模型调用失败时整次运行回滚，不会留下半截的用户消息。
- `GET /health`：健康检查。

## 时间字段

所有时间均为 UTC，序列化为带 `Z` 后缀的 ISO 8601，例如 `2026-11-22T12:37:54.123456Z`。
（SQLite 不保存时区，服务端会在输出时补上 UTC 标记。）

## V0.2 工具治理

### 工具注册表

- `POST /tools`：注册工具。body：`name`（`^[a-z][a-z0-9_.-]{1,63}$`）、`description`、
  `input_schema`（JSON Schema）、`permissions`、`timeout_seconds`（0–60）、
  `execution_type`（`builtin` | `mcp` | `executor`）、`enabled`。重名返回 409，
  `input_schema` 非法返回 422。
- `GET /tools`：列表（分页）。
- `GET /tools/{tool_id}`：详情。
- `PATCH /tools/{tool_id}`：更新（`description`/`permissions`/`timeout_seconds`/`enabled`）。

**注册工具不会产生执行能力。** `builtin` 只执行平台白名单里的实现；`mcp` 只能引用
`MCP_SERVERS` 里由运维声明的服务器；`executor` 交给 Docker 执行器（默认关闭），
且命令必须来自调用参数。

### 策略规则

- `POST /policy-rules`：`agent_id`（为空表示全局）、`tool_name`（或 `*`）、
  `effect`（`allow` | `deny`）、`priority`（默认 100）、`note`。
- `GET /policy-rules`：列表，可按 `agent_id` 过滤。

裁决顺序：**priority 大者优先 → agent 专属优先于全局 → 同层 deny 优先于 allow**；
没有任何 allow 命中即拒绝（deny-by-default）。

### 浏览器会话（`browser.*`）

`browser.*` 工具默认不注册（`BROWSER_ENABLED=false`），注册后也按上面的策略裁决。
会话是**进程内**状态：这里看到的是「此刻这台后端活着几个 Chrome」，不是历史记录。
详见 [browser-automation.md](features/tools/browser-automation.md)。

- `GET /browser/sessions`：当前租户活着的会话列表（`profile` / `agent_id` /
  `uptime_seconds` / `idle_seconds` / `last_action` / `last_url` / `last_screenshot`）。
  功能未启用时返回空列表。需要 `read`。
- `DELETE /browser/sessions/{profile}`：断开一个会话（关连接并杀掉 Chrome，登录态留在
  profile 目录）。跨租户或不存在一律 404——不返回 403，避免探测别的租户。
  需要 `write:tools`。

### 受控调用

`POST /agents/{agent_id}/tools/{tool_name}/invoke`

```json
{ "arguments": { "text": "hello" }, "conversation_id": null }
```

响应（注意：被拒绝也是 200，治理结论在响应体里）：

```json
{
  "run_id": "run_830791cf9d004836abf3aef2a2e43af0",
  "invocation_id": "...",
  "tool_name": "echo",
  "status": "succeeded",
  "allowed": true,
  "reason": "命中策略规则 ...（allow，priority=100）",
  "result": { "text": "hello" },
  "error_code": null,
  "error_message": null,
  "approval_id": null
}
```

`status` 取值：

| status | 含义 |
|---|---|
| `succeeded` | 通过治理并执行成功 |
| `denied` | 在治理阶段被拦下（未注册 / 停用 / 参数不合契约 / 策略拒绝），**没有执行** |
| `failed` | 通过治理但执行失败（超时、实现缺失等） |
| `pending_approval` | 工具声明了 `requires_approval`，已挂起等待人工确认；`approval_id` 给出待审批记录 |

`pending_approval` 时 `approval_id` 是待审批记录的 id，可用
`GET /approvals?status=pending` 查到同一条。

调用顺序固定为：**注册表 → JSON Schema → 策略 → 审计 → 执行**，任一步不过都不会进入下一步。
HTTP 状态码只表示请求本身是否被处理；策略拒绝不是 API 错误，因此返回 200 并在响应体中表达。

注意：工具执行成功会**立即提交**其调用记录，之后即便模型调用失败也不会回滚——
真实副作用不应被假装撤销。

注册工具与写策略需要 `admin`；`developer` 只能调用已被放行的工具。

### 大 payload 旁路（artifact.read）

工具结果超过 `TOOL_RESULT_OFFLOAD_CHARS`（默认 4000）时，**进模型上下文的不再是结果本身**，
而是一个信封：

```json
{
  "status": "succeeded",
  "result_omitted": true,
  "artifact": {
    "invocation_id": "…",
    "chars": 23110,
    "sha256": "…",
    "preview": "前 400 字符…"
  },
  "hint": "结果过大已旁路。需要细节时调用 artifact.read(invocation_id, offset, limit)，不要凭 preview 猜测。"
}
```

**数据没有丢**：完整结果仍在 `tool_invocations.result` 里，只是没进模型上下文。
模型用平台内建工具 `artifact.read` 按需取回：

```json
{ "invocation_id": "…", "offset": 0, "limit": 4000 }
```

返回 `{ invocation_id, tool_name, offset, limit, total_chars, text, eof }`——
按字符切片，单次上限同样是 `TOOL_RESULT_OFFLOAD_CHARS`。

要点：

- `artifact.read` 是**平台能力**，不用手工注册（按租户懒注册），在没有策略规则命中时
  默认放行；显式 deny 仍然生效，管理员也可以把它停用；
- 跨租户读不到别人的 `invocation_id`（`TenantScoped` 强制过滤），未命中即 `tool_not_found`；
- `tool_invocations.offloaded` / `result_chars` 两列记录哪些结果被旁路过；
- **SSE 的 `tool.result` 事件仍带全量结果**——帧不占上下文预算，旁路只影响"给模型看什么"。

详见 [features/tools/tool-result-offload.md](features/tools/tool-result-offload.md)。

### 隔离执行器（executor）

注册时 `execution_type=executor`，`config` 只允许声明运行时、镜像与网络：

```json
{
  "name": "run_python",
  "execution_type": "executor",
  "config": {"runtime": "python", "image": "python:3.12-slim", "network": "corp-net"},
  "input_schema": {
    "type": "object",
    "properties": {"command": {"type": "string"}},
    "required": ["command"],
    "additionalProperties": false
  }
}
```

约束（违反返回 422）：

- `config.runtime` ∈ `shell` | `python`；
- `config` 不允许出现 `command` / `argv` / `cmd`——命令必须来自调用参数；
- `input_schema` 必须把 `config.command_argument`（默认 `command`）声明为 `string`
  且列为必填；
- `config.image` 只允许字母、数字与 `. _ - / : @`，且不能以 `-` 开头；
- `config.inputs` 见下方「输入文件挂载」。

`config.network` 可选，声明容器要挂载的 Docker 网络名：

- 缺省 → `none`（完全禁网，与既有行为一致）；
- 只允许字母、数字与 `. _ -`，且不能以 `-` 开头、长度 ≤ 64；
- 必须在平台白名单 `EXECUTOR_NETWORK_ALLOWLIST` 内，否则 **403**
  `policy_denied`（白名单为空 = 只允许 `none`）；
- `host` **永远拒绝**（403），白名单写了也不行——它把容器接进宿主机网络栈。

白名单在**注册时**与**执行时**各校验一次：运维收紧白名单后，
已经注册的老工具立刻失效。

详见 [features/execution/executor-network.md](features/execution/executor-network.md)。

调用：`{"arguments": {"command": "print(1+1)"}}`。成功响应节选：

```json
{
  "status": "succeeded",
  "result": {
    "exit_code": 0,
    "stdout": "2\n",
    "stderr": "",
    "stdout_truncated": false,
    "stderr_truncated": false,
    "duration_ms": 412,
    "artifacts": [{"path": "report.txt", "size": 14, "sha256": "...", "artifact_id": "..."}]
  },
  "artifacts": [
    {"id": "...", "path": "report.txt", "size_bytes": 14, "sha256": "...", "tool_name": "run_python"}
  ]
}
```

失败时 `status=failed`，`error_code` 取值：

| error_code | 含义 |
|---|---|
| `tool_execution_failed` | 容器退出码非 0（`error_message` 带截断后的 stderr） |
| `tool_timeout` | 超过工具或 `EXECUTOR_TIMEOUT_SECONDS` 限制 |
| `executor_not_available` | 执行器未启用、找不到可执行文件或 Docker 不可用 |
| `executor_error` | 执行器返回无法解析或不兼容的结果 |
| `tool_arguments_invalid` | 缺少命令参数或参数不符合 schema |

#### 输入文件挂载

`config.inputs` 声明哪些调用参数承载**产物 id**，以及它们要挂到容器里的什么位置：

```json
{
  "config": {
    "runtime": "python",
    "inputs": [
      {"argument": "file_id", "target": "input/data.csv", "required": true}
    ]
  },
  "input_schema": {
    "type": "object",
    "properties": {"command": {"type": "string"}, "file_id": {"type": "string"}},
    "required": ["command"],
    "additionalProperties": false
  }
}
```

- `argument`：工具参数名，模型把**产物 id**（`ToolArtifact.id`）放在这里；
- `target`：容器内 `/workspace` 下的相对路径；
- `required`：缺参时直接失败（`false` 时缺参就少挂一个）。

注册期约束（违反返回 422 `validation_error`）：`inputs` 必须是数组、至多 16 项、
`argument` 匹配 `^[a-z_][a-z0-9_]{0,63}$`、`target` 必须是安全相对路径
（不能含 `..`、绝对路径或盘符，首段不能是 `output`）、`target` 不能重复、
且 `argument` 必须在 `input_schema` 里声明为 `string`。

执行期：来源**只能是当前租户登记过的产物**（`ToolArtifact`），
挂载一律只读（`:ro`），不区分「产物不存在」与「属于别的租户」——
两种情形都是 `status=failed` + `error_code=tool_arguments_invalid`。

详见 [features/execution/executor-input-mounts.md](features/execution/executor-input-mounts.md)。

产物接口：

- `GET /artifacts`：分页列出**本租户**的全部产物索引，可选 `run_id`、`conversation_id`、
  `agent_id`、`tool_name` 过滤；按生成时间倒序。`agent_id` 按「产出它的那次运行属于哪个
  Agent」过滤（产物表没有 agent 列，借 `Run` 反查），所以它是**跨会话**的智能体视角。
  租户隔离由 ORM 强制过滤（`ToolArtifact` 是 `TenantScoped`），
  跨租户不可见。返回 `Page[ToolArtifactRead]`，只含索引不含文件内容。
- `GET /tool-invocations/{invocation_id}/artifacts`：分页列出一次调用的产物索引。
- `GET /artifacts/{artifact_id}/download`：下载文件，固定 `application/octet-stream`
  + `Content-Disposition: attachment`；文件缺失返回 404 `artifact_not_found`。
- `GET /artifacts/{artifact_id}/preview`：把产物转成 Markdown 给界面在线预览。
  返回 `{ "artifact_id", "filename", "format", "markdown" }`。
  目前只支持 Word（`.docx`）；格式不支持、文档损坏或服务端缺 `python-docx`
  都返回 422（缺依赖不是 500——「装个依赖就好了」不该以崩溃的形式出现）。
  详见 [features/execution/doc-preview.md](features/execution/doc-preview.md)。
- `GET /artifacts/{artifact_id}/content`：图片产物的内联预览（缩略图/大图），返回真实
  图片类型（`image/png`、`image/jpeg` …）+ `Content-Disposition: inline` +
  `X-Content-Type-Options: nosniff`。只放行位图（png/jpg/jpeg/webp/gif/bmp）；
  SVG 这类能执行脚本的格式仍然只能下载（422）。分级与 Word 预览一致：L4 也允许，
  不写下载审计——真正离开平台的是 `/download`。
- `GET /agents/{agent_id}/workspace?path=`：只读列出该 Agent **工作目录**（桌面端选中的
  文件夹）的一层内容，返回 `{ "root", "path", "entries", "truncated" }`，条目为
  `{ "name", "path", "type": "dir"|"file", "size", "modified_at" }`。Agent 未开启本地目录
  返回 403；桌面端未选择目录、或目录授权快照与 Agent 记录不一致返回 409。
  路径只接受相对路径，遍历不跟随符号链接。
- `GET /agents/{agent_id}/workspace/content?path=&download=`：读取工作目录里的一个文件。
  位图默认 `inline`（真实 `image/*`），其他格式与 `download=true` 一律
  `application/octet-stream` + attachment。
- `GET /agents/{agent_id}/workspace/changes?conversation_id=`：列出该会话**最近一次运行**
  期间工作区里新增/修改的文件，返回 `{ "run_id", "started_at", "finished_at", "entries", "truncated" }`，
  条目为 `{ "path", "size", "modified_at" }`。时间窗两边各放宽 5 秒（文件系统时间戳抖动）；
  单次最多 200 条、最多扫描 5000 个目录项，超了 `truncated=true`。
  这些文件**不登记** `ToolArtifact`，界面只展示、不能「添加为输入」。
- 只收集 `/workspace/output` 下的普通文件；不跟随符号链接，拒绝 `../` 与绝对路径；
  大小与 SHA-256 以宿主机重新读取为准。

详见 [features/execution/artifact-center.md](features/execution/artifact-center.md)。

> 隔离由 Docker 提供：`--network none`、`--read-only`、`--cap-drop ALL`、
> `--pids-limit` / `--memory` / `--cpus`、默认非 root（Windows 例外）。
> 执行器本身不是安全边界。

### 观测

- `GET /agents/{agent_id}/tools`：该 Agent 视角下每个工具的可用性（`allowed` + `reason`）。
- `GET /tool-invocations`：调用记录，可按 `run_id`、`tool_name` 过滤。
- `GET /audit-logs`：审计事件，可按 `run_id`、`action`、`resource`、`actor` 过滤。
  `action` / `resource` / `actor` 都是**前缀匹配**（`run_id` 是精确匹配）——
  动作名有近 40 种，按前缀才能一次看全一族。**通配符会被转义**：
  搜 `%` 不会变成"匹配所有"。分页参数 `limit` / `offset`，`total` 如实上报。
- `GET /audit-logs/actions`：本租户已出现过的审计动作清单（去重、排序）。
  由实际数据生成，不是硬编码的常量表。
- `GET /audit-logs/verify`：校验当前租户的审计哈希链**与外部锚点**，返回
  `{ valid, checked, legacy, broken_at, reason, anchored_seq, anchor_count,
  anchors_valid, anchor_broken_at, anchors_pending }`。
  `anchors_valid=false` 表示锚点链断裂、锚定目标被删/改，或当前链头回退到
  已锚定 seq 之前（尾部删除）。
- `POST /audit-logs/anchor`：立即锚定当前链头（`write:policy`）。锚定本身会写
  一条 `audit.anchor`，链头随之前进；返回锚点记录。201。
- `GET /audit-logs/anchors?limit=`：最近的锚点记录，新的在前。
- 审计事件里包含 `tool.register` / `tool.update` / `policy.create` / `tool.invoke` /
  `tool.execute.failed` / `skill.*` / `apikey.*` / `tenant.*` / `membership.*` /
  `agent.create` / `agent.update` / `agent.delete` / `agent.version.*` /
  `agent.release.*` / `secret.created` / `secret.rotated` / `secret.deleted` / `secret.use` /
  `team.created` / `team.updated` / `team.deleted` / `team.run` /
  `workflow.started` / `workflow.resumed` / `workflow.run_started` /
  `workflow.approved` / `workflow.rejected` / `workflow.definition_created` /
  `workflow.definition_updated` / `workflow.definition_deleted`。
  审计只记录参数**键名**，不记录参数值；Agent 更新额外记「改了哪些字段」，
  同样不记字段的值。

审计日志是只追加的：没有更新/删除接口，ORM 层也会拒绝 UPDATE/DELETE。
`legacy` 是引入哈希链之前写入的行数（未链接，不影响结论）。
配置了外部锚定后，删除「已锚定」的记录会被 `anchors_valid=false` 检出；
锚点之后的未锚定尾部仍不在保护范围内（见 security.md 与
[features/governance/audit-anchoring.md](features/governance/audit-anchoring.md)）。

### Agent Loop 中的工具调用

模型可以在一轮回复中提出工具调用，平台会逐个走上述治理流程，并把结果（含拒绝原因）
回灌给模型继续推理，最多 `MAX_TOOL_ITERATIONS`（默认 24，可运行时调整，上限 200）轮。
只有**策略已放行**的工具才会出现在模型可用的 tools 列表里。

## 认证与密钥管理

全部端点需要 `write:keys`（即仅 admin）。

- `POST /api-keys`：`{ name, role, user_id? }`，响应里包含 **仅出现一次** 的 `api_key` 明文。
  `user_id` 省略时自动建一个 `api_key:<key_id>` 来源的人并绑定；给了就绑到那个人。
- `GET /api-keys`：列表（分页），只返回 `key_prefix`，不含明文或哈希。
- `PATCH /api-keys/{id}`：`{ enabled?, user_id? }`，启停密钥 / 改绑到人；
  停用最后一个可用 admin 密钥返回 409。改绑后偏好**跟着人走**，不跟着密钥走。
- `GET /users`：当前租户里的人。`read` 权限。响应
  `[{ "id", "tenant_id", "subject", "display_name", "auth_source", "created_at", "updated_at" }]`。
  这是**按人**的视角：同一个人名下的多把密钥在这里只出现一次。
- `POST /users`：手工建一个人。`write:members` 权限（仅 admin）。body
  `{ "display_name", "subject? }`，`subject` 省略时自动生成 `local:<uuid>`。
  之后可以把多把密钥绑到他名下。写审计（`user.create`）。

`/health`、`/docs`、`/openapi.json` 为公开端点。

### 流式（SSE）

`POST /conversations/{id}/messages/stream`，`Content-Type: text/event-stream`。

事件（每条为 `event: <name>` + `data: <json>`）：

| event | data |
|---|---|
| `run.started` | `{ run_id }` |
| `delta` | `{ text }` 增量文本 |
| `tool.call` | `{ tool, arguments }` |
| `tool.log` | `{ tool, stream, text }`——执行器日志行，容器还在跑就到了 |
| `tool.result` | `{ tool, status, error_code, result, renderer }`——`renderer` 是前端渲染器名（空串 = 默认） |
| `run.limit_reached` | `{ reason, used, limit }`——硬上限截断（`reason` = `duration` / `tool_calls`）；随后仍会有 `completed` |
| `completed` | `{ run_id, user_message, assistant_message }` |
| `error` | `{ code, message, resumable? }` |

鉴权、配额与会话存在性在**建立流之前**校验，因此那几类失败仍是 401/403/404/429；
一旦开始推送，后续错误只能以 `error` 事件表达（HTTP 状态已是 200）。

模型暂时性中断（`model_timeout` / `model_unavailable` / `model_provider_error` /
`rate_limited`）会保留最新安全断点；这类 `error` 事件带 `resumable: true`，可用
`POST /conversations/{id}/runs/{run_id}/recover` 从该模型边界续跑同一次运行，
不重放已完成的工具调用。其他失败清掉断点，不返回 `resumable`。

运行本身在独立任务里执行：客户端断开只退订，运行继续跑完并落库。

### 断线续传

`GET /runs/{run_id}/events/stream?after=<seq>`，`text/event-stream`。

- 游标来自 `after` 查询参数或标准 `Last-Event-ID` 头（`after` 优先，取较大语义上的后者）。
- 每条事件带 `id: <seq>`；回放从 `seq > after` 开始。
- 运行仍为 `running` 时持续跟随（轮询间隔 `RUN_STREAM_POLL_SECONDS`），
  直到终态或超过 `RUN_STREAM_MAX_SECONDS`，最后发一条 `stream.end`：
  `{ run_id, status, reason? }`（`reason=timeout` 表示跟随超时）。
- 事件类型里 `run.completed` 是运行生命周期记录（含计数），
  `completed` 是带最终消息的交付事件，重连方用它重建结果。
- **增量文本不落库**：重连能拿到生命周期事件与最终消息，但拿不回已流出的那段文字。

### MCP 工具

- `POST /mcp/servers/{server_name}/sync`：连接已声明的 MCP 服务器，把其工具同步进
  注册表。响应 `{ "server", "registered": [Tool...], "skipped": ["<工具名>: <原因>"] }`。
  `inputSchema` 非法的工具会被跳过而不是写入坏契约。
- 同步得到的工具 `name` 形如 `echo.echo`，`execution_type=mcp`，
  `config={"server": "...", "tool": "..."}`。
- 注册 MCP 工具时，`config.server` 必须能通过服务器清单解析到，否则 422；
  执行阶段若服务器已不存在，返回 `failed` + `tool_execution_failed`。

### MCP 服务器管理

MCP 服务器有两个来源：`MCP_SERVERS` 环境变量声明的（`source=env`），
以及平台超管从市场装进受管目录的（`source=installed`）。**没有任何接口能写入
command / args / env**——一条 `command` 就是一次任意进程启动。

- `GET /mcp/servers`：服务器清单。`read` 权限。响应
  `{ "servers": [{ "name", "description", "command", "args", "env_keys", "timeout_seconds", "source", "url", "transport", "header_keys" }] }`。
  **只列环境变量与请求头的名，不列值**；**命令行与远端地址只给平台超管看**
  （其余角色拿到空串，口径与插件目录一致）。
  `transport` 是 `stdio`（本地子进程）或 `http`（streamable-http）；`url` 非空即 http。
- `GET /mcp/market`：市场条目。`read` 权限。响应
  `{ "entries": [{ "name", "description", "command", "args", "env_keys", "timeout_seconds", "installed", "url", "transport", "header_keys" }] }`。
  与清单接口同口径：命令行与地址对非平台超管是空串。
- `POST /mcp/servers/{name}/install`：从市场装一个服务器。**仅平台超管**。
  已存在同名返回 409；市场里没有返回 404。写审计（`mcp.server.install`）。
- `DELETE /mcp/servers/{name}`：从受管目录卸载。**仅平台超管**。
  不存在返回 404；`env` 来源的服务器不可卸载（409）。写审计（`mcp.server.uninstall`）。
- `POST /mcp/servers/{name}/tools/preview`：连上去列出这个服务器提供的工具
  （名字 + 描述）。`read` 权限。**只读**：不写数据库、不注册工具。
  响应 `{ "server", "tools": [{ "name", "description" }] }`。
- `POST /mcp/market/upload`：上传 zip 形式的 MCP 服务器包到市场目录。
  **仅平台超管**。`multipart/form-data`，字段名 `file`。包里要有 `mcp.json`
  （可在包根目录或它的一层子目录里）。**投放 ≠ 执行**：上传只让条目出现在
  市场里，装进受管目录仍是另一次操作。体积超限返回 413，同名返回 409，
  包不合法（含 zip-slip 路径、符号链接成员、缺清单）返回 422。
  写审计（`mcp.market.publish`）。

详见 [docs/features/tools/mcp-servers.md](features/tools/mcp-servers.md)。

### 斜杠命令

命令目录在服务端，是前端菜单、`/help` 输出与将来通道接入的**唯一真相源**。

- `GET /slash/commands`：返回命令目录。每条含 `name` / `command` / `aliases` /
  `usage` / `description` / `category` / `action` / `handler`。
  `action` 区分**在哪儿执行**：`client` 的在浏览器里就地做（不发请求），
  `server` 的要回服务端取数据。
- `POST /slash/execute`：执行一条**服务端**命令，body
  `{ command, args?, conversation_id? }`，返回 `{ command, title, content, data }`。
  - `content` 是给人看的正文，`data` 是结构化结果；
  - 未知命令 404；客户端命令 422；缺 `conversation_id` 422；
    会话不存在（或属于别的租户）404；
  - 服务端命令**只读且不调模型**，因此不产生 token 消耗。需要 `read` 权限；
  - 执行写审计（`slash.execute`）。

  ```json
  {
    "command": "/status",
    "title": "会话状态",
    "content": "会话：...\n模式：craft\n最近一次运行：succeeded（...，token 未上报）",
    "data": { "conversation_id": "...", "run": { "status": "succeeded", "prompt_tokens": null } }
  }
  ```

**不认识 `/` 开头的输入就当普通消息**——命令不能吃掉用户输入。

详见 [docs/features/conversations/slash-commands.md](features/conversations/slash-commands.md)。

### 技能

- `POST /skills`：创建技能，body `{ name, description, instructions, enabled }`；
  重名 409，名称或指令不合法 422。需要 `write:skills`（仅 admin）。
- `POST /skills/import`：导入单个 `SKILL.md`，body `{ markdown }`；返回 `Skill`。
  重名 409，文件头不合法 422。需要 `write:skills`。
- `GET /skills`：列表（分页，按名称排序）。
- `GET /skills/{id}`：详情。
- `PATCH /skills/{id}`：更新 `description` / `instructions` / `enabled`。
- `DELETE /skills/{id}`：删除技能，204。
  **被 Agent 引用时返回 409**，不删除——`details.skill` 是技能名，
  `details.referenced_by` 列出引用它的 Agent（`id` + `name`）。
  要删得先把引用从这些 Agent 里摘掉。跨租户访问同样是 404。

### 技能包与 SkillHub

技能包 = `SKILL.md` + 资源文件；SkillHub 是运维维护的**本地目录**
（`SKILL_HUB_DIR`，默认 `backend/hub/skills`），每个子目录是一个条目。
包内**不含可执行代码**（可执行后缀一律拒绝），所以这些操作用
`write:skills` 就够——技能只是往 system prompt 里加文本。

- `GET /skill-hub`：列出 hub 条目（分页），支持 `q` 关键词。
  响应 `Page[SkillHubEntryRead]`，条目含 `id` / `name` / `description` /
  `resources`（资源文件清单）/ `installed`（**当前租户**是否已装上）。
- `GET /skill-hub/{entry_id}`：条目详情。
- `POST /skill-hub/{entry_id}/install`：装进**当前租户**，返回 `SkillPackageRead`。
  同名技能已存在 → 409。
- `DELETE /skill-hub/{entry_id}`：从 hub 删条目，204。
- `POST /skill-hub/upload`：上传 zip 技能包（multipart，字段 `file`）。
  不是合法 zip / 没有 `SKILL.md` / 含可执行文件 / 路径逃逸 → 422；
  体积或文件数超限 → 413。依赖 `python-multipart`，缺失时该端点返回 501。
- `GET /skill-packages`：列出当前租户里**从包装的**技能（分页）。
- `DELETE /skill-packages/{skill_name}`：卸载已安装的技能包，204。
  被 Agent 引用 → 409，`details.referenced_by` 列出引用者。

详见 [docs/features/tools/skill-packages.md](features/tools/skill-packages.md)。
  需要 `write:skills`。
- `GET /skills/{id}/references`：引用者清单，`{ skill, agents: [{ id, name }] }`。
  只读权限即可——用户要在**删除之前**看见「还有谁在用」。
- Agent 的 `skill_names` 引用已存在的技能名；引用了不存在的技能返回 422
  且 `details.missing` 列出缺失项。

运行时技能内容并入 system prompt，受 `SKILL_MAX_CHARS` 限制；停用或缺失的技能会被跳过，
实际生效列表见 `run.started` 事件的 `skills` 字段。

### 本地插件

插件是**服务端插件目录**里的子目录（每个子目录一份 `plugin.json` 清单）。
插件目录里的 `command` 是任意进程启动，所以**只有平台超管**能装插件进来。

- `GET /tools/plugins`：列出已发现的插件。
  响应 `[{ name, description, version, kind, icon, group, input_schema, permissions,
  timeout_seconds, read_only, requires_approval, config_fields, skills, installed, ui }]`，
  `installed` 表示本租户是否已注册，`ui.renderer` 是前端渲染器名（空串 = 默认渲染器），
  `ui.entry` 是插件自带前端入口（相对路径，前端加载器尚未接）。需要 `read:tools`。
- `POST /tools/plugins/{name}/register`：把插件注册进**当前租户**的工具表，
  返回 `Tool`。插件不在目录里 → 404；同名工具已存在 → 409；
  `kind` 不是 `tool` → 422（技能插件走下面的导入接口）。需要 `write:tools`（admin）。
- `POST /tools/plugins/{name}/skills/import`：把 `kind=skill` 插件的
  `skills/*/SKILL.md` 导进当前租户技能库，返回 `{ plugin, imported }`。
  导入的技能 `enabled=false`、`package_source=plugin:<name>`；
  同名技能来自别处 → 409。需要 `write:tools`。
- `GET /tools/plugins/hooks`：列出本租户已启用的钩子与宿主上可用的钩子插件，
  返回 `{ bindings: [{ plugin_name, events, enabled }], available: [name] }`。需要 `read:tools`。
- `PUT /tools/plugins/{name}/hook`：在本租户启用钩子插件，
  body `{ "events": ["before_tool"] }`（省略表示按清单声明全订）。
  不是 hook 的插件 → 422；插件不存在 → 404。需要 `write:tools`。
- `DELETE /tools/plugins/{name}/hook`：停用钩子，204。没启用过 → 404。需要 `write:tools`。
- `GET /tools/plugins/{name}/ui/{path}`：取插件自带前端的一个文件。
  只出插件目录下的 `ui/` 子树，只出白名单类型
  （`.js/.mjs/.css/.json/.map/.svg/.png/.jpg/.webp/.gif/.woff2`），
  越界、未知扩展名、没有自带界面 → 404。需要 `read:tools`。
- `GET /tools/plugins/{name}/config?agent_id=…`：读某个 Agent 的插件配置，
  响应 `{ tool_name, agent_id, fields, config }`，`config` 已合并清单默认值。
  需要 `read:tools`。
- `PUT /tools/plugins/{name}/config?agent_id=…`：整体覆盖配置，body `{ config }`。
  未知字段 / 必填缺失 / 类型不符 → 422。需要 `write:tools`。
- `DELETE /tools/plugins/{name}/config?agent_id=…`：删掉配置（回到默认值），204。
  需要 `write:tools`。
- 注册后的工具 `execution_type=plugin`，`config={"plugin": "<名字>", "version": "<版本>"}`——
  **只存插件名**，插件的位置与命令行不在数据库里。
  插件声明了渲染器时额外带 `renderer`，声明了自带前端时带 `ui_entry`
  （都是展示提示，不是路径也不是命令）。
- 也可以用 `POST /tools` 直接建 `execution_type=plugin` 的工具，
  但 `config.plugin` 必须指向已发现的插件，否则 422。
- 插件工具与其它工具走**同一条治理链**：Schema 校验 → 策略（默认拒绝）→ 审计 → 执行。
  插件不存在时返回 `failed` + `tool_execution_failed`。

### 插件市场

市场是**运维维护的目录**（默认 `backend/market/plugins`，`PLUGIN_MARKET_DIR` 可改），
每个子目录是一个条目（`plugin.json` + 实现，目录名必须等于清单里的 `name`）。

- `GET /tools/plugins/market`：浏览市场。支持 `q`（关键词）与 `category`。
  响应 `[{ id, name, title, description, summary, version, kind, author, category,
  group, tags, icon, permissions, read_only, renderer, ui_entry, config_fields, skills,
  installed, installed_version, upgrade_available }]`。需要 `read:tools`。
- `GET /tools/plugins/market/{id}`：条目详情。找不到 → 404。
- `POST /tools/plugins/market/{id}/install`：把条目复制进插件目录。
  已装过 → 409；条目不存在 → 404。**需要平台超管**（`is_platform_admin`），否则 403。
- `POST /tools/plugins/market/{id}/upgrade`：把已装插件换成市场版本。
  未装 → 404；同版本 → 409；市场版本更旧 → 409，带 `allow_downgrade=true` 才换。
  **需要平台超管**。
- `DELETE /tools/plugins/market/{id}`：从插件目录卸载。**需要平台超管**。
- `POST /tools/plugins/market/upload`：上传 zip 插件包（multipart，字段 `file`）。
  不是合法 zip / 没有 `plugin.json` / 路径逃逸 → 422；体积超限 → 413。
  **需要平台超管**。依赖 `python-multipart`，缺失时该端点返回 501。

安装**不等于**启用：装完还要 `POST /tools/plugins/{name}/register` 注册进租户，
再加 allow 规则才能调用。

详见 [features/tools/plugin-protocol.md](features/tools/plugin-protocol.md)。

## 偏好设置

个人偏好按「租户 + **人**」存，只影响本人看到的界面。

「人」是 `users` 表里的记录，密钥通过 `user_id` 绑定到人——**同一个人用多把密钥
登录看到的是同一套偏好**。

- `GET /preferences`：读当前**人**的偏好。`read` 权限。
  响应 `{ "preferences": { "<键>": <值> } }`。
- `PUT /preferences`：整体合并写入。`write:preferences` 权限（**所有角色都有**）。
  body `{ "preferences": { "<键>": <值> } }`；值为 `null` 的键表示删除该偏好。
  返回写入后的**完整**偏好表。键名非法或值超限返回 422。
- `DELETE /preferences/{key}`：删一个偏好（幂等）。`write:preferences` 权限。
  返回剩余的完整偏好表。

详见 [docs/features/client/preferences.md](features/client/preferences.md)。

## 运行时配置管理

租户级的**行为参数**覆盖：运维可为每个租户单独调整上下文预算、工具轮次、
输出 token 上界这类参数，改完**立即生效**（不必重启、不必改 `.env`）。

取值优先级：**显式环境变量 > 租户级覆盖 > `Settings` 默认值** ——
环境变量是运维的最终控制权，界面改的值压不过它。

- `GET /runtime-settings`：列出当前租户已设置的覆盖项。`read` 权限。
  响应 `[{ "key", "value_type", "has_value", "source", "updated_at" }]`——
  **不含值**（值是加密落库的凭据级数据）。
- `GET /runtime-settings/effective`：白名单键的**当前生效值**。
  `read` 权限。白名单只含行为参数、不含任何凭据。
- `GET /runtime-settings/{key}`：单个键的覆盖项。`read` 权限。跨租户 404。
- `PUT /runtime-settings/{key}`：写入/更新一个覆盖项。`write:policy` 权限。
  body `{ "value": <值> }`；键不在白名单返回 422。
- `DELETE /runtime-settings/{key}`：删一个覆盖项（幂等，回落到默认值）。`write:policy` 权限。

写入**先审计后执行**，审计只记键名不记值；被拒的写入也留审计（`decision="deny"`）。
默认关闭（`RUNTIME_SETTINGS_ENABLED=false`）时端点返回 404。

详见 [docs/features/operations/runtime-settings.md](features/operations/runtime-settings.md)。

## 备份自动调度

备份的**落盘与定时**侧：把当前租户的数据写到存储后端（本地目录或远端 WebDAV），
并按 cron 表达式自动跑。既有的 `/backup/export`（JSON 进响应体）与
`/backup/import`（合并恢复）语义不变。

- `POST /backup/snapshot`：立刻备份一次并落盘到存储后端。`write:agents` 权限。
  返回一次执行记录 `{ "id", "status", "storage_key", "size_bytes", "error" }`。
- `GET /backup/runs`：当前租户的备份执行记录。`read` 权限。
- `GET /backup/runs/{run_id}`：单次执行记录。`read` 权限。跨租户 404。
- `GET /backup/files`：存储后端里当前租户的备份对象 key。`read` 权限。
- `GET /backup/schedule`：自动备份的当前状态（开关 / cron 表达式 / 下次触发时间 /
  保留份数）。`read` 权限。

备份失败写一条 `backup.failed` 审计并把执行记录标成 `failed`，**不影响其它租户**。
自动调度默认关闭（`BACKUP_SCHEDULE_ENABLED=false`）。

详见 [docs/features/operations/backup-schedule.md](features/operations/backup-schedule.md)。

## 管理员后台（平台超管）

跨租户的控制台。**所有端点都要求平台超管**：`platform_admin` 标记**且**角色为
admin；该标记只能由引导流程或运维直接改库授予，**没有任何 API 能写它**。

- `GET /admin/overview`：平台级计数（跨租户）。响应
  `{ "tenants", "active_tenants", "api_keys", "memberships", "tool_definitions", "runs", "artifacts", "audit_logs" }`。
- `GET /admin/tenants`：全部租户 + 每个租户的成员数与密钥数。响应
  `[{ "id", "name", "status", "created_at", "updated_at", "member_count", "api_key_count" }]`。
- `GET /admin/tenants/{tenant_id}/members`：某租户的成员（跨租户读）。响应
  `[{ "id", "tenant_id", "subject", "role", "created_at" }]`。
- `GET /admin/tenants/{tenant_id}/api-keys`：某租户的密钥（跨租户读）。响应
  `[{ "id", "name", "tenant_id", "role", "enabled", "is_platform_admin", "key_prefix", "created_at", "last_used_at", "user" }]`。
  `user` 是这把密钥绑到的人（`null` 表示还没绑）。
  **只有摘要与前缀，没有明文**（库里只有 SHA-256 摘要）。
- `GET /admin/tenants/{tenant_id}/users`：某租户里的人及其名下密钥（跨租户读）。响应
  `[{ "id", "tenant_id", "subject", "display_name", "auth_source", "created_at", "updated_at", "api_keys": [...] }]`。
- `PATCH /admin/tenants/{tenant_id}/api-keys/{key_id}`：把某把密钥改绑到该租户里的某个人。
  body `{ "user_id" }`。**只能绑到同一个租户里的人**（跨租户搬数据不允许）。
  写审计（`apikey.rebind_user`）。改绑后偏好**跟着人走**，不跟着密钥走。
- `PATCH /admin/tenants/{tenant_id}`：启用/停用租户，body `{ "status": "active" | "disabled" }`。
  停用**当前超管自己所在的租户**返回 409。写审计（`admin.tenant.status_changed`）。
- `GET /admin/audit-logs`：跨租户审计日志，`limit`（≤200）/ `offset` 分页，时间倒序。
  响应是仓库统一的分页信封 `{ "items", "total", "limit", "offset" }`。

详见 [docs/features/governance/admin-console.md](features/governance/admin-console.md)。

## 运行记录与限额

- `GET /me`：当前身份（`key_id`、`name`、`role`、`permissions`），供前端决定显示哪些操作。
  另外带 `system_prompt_max_chars`——系统提示词的字符上限。
  前端输入框按它设 `maxLength`，免得出现「能写进去却存不回来」。
- `GET /runs`：运行列表（`limit` / `offset` 分页，返回统一分页信封），可按 `agent_id`、
  `conversation_id`、`status` 过滤。`q` 是**前缀**匹配，同时命中运行 id 与会话 id
  （界面只有一个搜索框）；`%` / `_` 按字面量处理，不会变成通配符。
- `GET /runs/{run_id}`：单次运行详情。
- `GET /runs/{run_id}/events`：事件流（按 `seq` 升序，`limit` / `offset` 分页）。

## 目标计划与跨会话交接

目标驱动执行的那份计划状态另存一份在 `goal_plans` 表里，作为跨会话交接的锚点
（事件流只属于那一次 run，新会话读不到它）。

- `GET /goal-plans`：计划列表，可按 `conversation_id` / `status` 过滤。
  会话可见性按 ABAC 过滤——**看得到会话才看得到计划**。
- `GET /goal-plans/{plan_id}`：计划详情，返回计划本体与**交接包**
  （目标、已确认成果、未完成步骤、执行上限、下一步）。
- `POST /goal-plans/{plan_id}/handoff`：把计划交给另一个会话，body 是
  `{"conversation_id": "..."}`。返回交接包，计划的归属同时切到目标会话。
  需要 `write:agents` 权限，目标会话必须存在且当前身份可读。

详见 [features/agents/goal-driven-execution.md](features/agents/goal-driven-execution.md) §6.2。

事件类型：`run.started`、`context.trimmed`、`model.request`、`model.response`、
`tool.log.summary`、`tool.result`、`run.completed`、`run.failed`、
`run.budget_exhausted`、`run.limit_reached`、`workspace.image.attached`、
`workspace.image.skipped`、`knowledge.rerank.fallback`。

`run.limit_reached` 的字段是 `{ iteration, reason, used, limit }`；`reason`
为 `duration`（墙钟到点）或 `tool_calls`（执行次数到点）。它是**收尾事件**：
之后一定跟着 `run.completed`，运行状态仍是成功——「跑太久」不等于「跑失败」。

执行器日志分两路：**实时流**里是 `tool.log` 帧
（`{ tool, stream, text }`，`stream` 为 `stdout` / `stderr`，全文不截断）；
**运行事件**里只留一条 `tool.log.summary`（`{ iteration, tool, chars }`）——
增量文本不落库（一次执行可能有几十万行，全存会把库撑爆），
重连方知道「有过这些输出」，但拿不回全文。
详见 [executor-streaming-logs.md](features/execution/executor-streaming-logs.md)。

`run.started` 与每次 `model.request` 的 payload 里带一个 `context` 字段，
是**上下文占用分解**（字符口径）：

```json
{
  "budget_chars": 24000,
  "used_chars": 25312,
  "system_chars": 1200,
  "agent_prompt_chars": 800,
  "skills_chars": 200,
  "mode_hint_chars": 120,
  "memory_chars": 0,
  "summary_chars": 0,
  "history_chars": 5000,
  "tool_result_chars": 19000,
  "overhead_chars": 112,
  "tool_spec_chars": 788,
  "kept_messages": 15,
  "dropped_messages": 0,
  "truncated_newest": false,
  "system_parts_known": true,
  "over_budget": true,
  "request_chars": 26100
}
```

`used_chars` 与 `context_max_chars` **同口径**，可直接比较；
`tool_spec_chars`（工具定义）与 `tool_result_chars`（工具循环里累积的工具结果）
**不受该预算约束**（工具定义不能裁，工具结果由下面的裁剪机制单独处理），
所以 `request_chars` 才是这次请求真正带走的字符数。
`system_parts_known=false` 表示从检查点续跑、system 的分项构成不可还原
（此时五个分项为 0，但 `system_chars` 照实给出）。

`context.trimmed` 事件有两类，用 `stage` 区分：

- `stage="history_load"`：初始装载时按预算丢弃了历史；
- `stage="tool_loop"`：工具循环里超预算，请求前裁剪过。payload 形如

```json
{
  "stage": "tool_loop",
  "dropped_tool_groups": 1,
  "truncated_tool_results": 0,
  "dropped_history_messages": 0,
  "saved_chars": 1043,
  "used_chars": 1101,
  "max_chars": 24000,
  "still_over_budget": false
}
```

`still_over_budget=true` 表示裁到底仍然超预算（如实上报，不假装压进去了）。
裁剪保证 assistant 的工具调用消息与它的 tool 结果**成对**处理，不会拆散成非法序列。

详见 [features/conversations/context-breakdown.md](features/conversations/context-breakdown.md)、
[features/conversations/context-trim.md](features/conversations/context-trim.md)。

### 限流与配额

| 限制 | 配置 | 计数维度 | 超限 |
|---|---|---|---|
| 请求频率 | `RATE_LIMIT_PER_MINUTE`（默认 120） | 每个 API Key 每分钟 | 429 `rate_limited` + `Retry-After` |
| 运行次数 | `DAILY_RUN_QUOTA`（默认 200） | 每个 API Key 每 24 小时 | 429 `quota_exceeded` |

设为 `0` 即关闭对应限制。限流后端由 `RATE_LIMIT_BACKEND` 选择：
`memory`（进程内，单实例）或 `redis`（多副本共享，需 `REDIS_URL`）；
对外契约（429 + `Retry-After` + 错误码）与后端无关。
失败的运行同样占用配额，避免靠制造失败绕过限额。

## 代码仓库（git）

**范围由运维划定**：`GIT_REPOSITORY_ROOTS` 是逗号分隔的绝对路径，
**留空 = 不开放 git 能力**（不注册 `git.*` 工具，下面的接口一律返回 422）。
范围之外的路径一律拒绝——路径必须是仓库内的相对路径，不接受绝对路径与 `..`。

- `GET /git/repositories`：列出允许操作的仓库，响应 `{ "repositories": [...], "total" }`。
  每个条目含 id / name / path / is_repo。需要 `read`。
- `GET /git/status?repo=`：仓库状态。需要 `read`。响应含 branch / upstream /
  ahead / behind / head / files / file_count / added / removed；
  同一个文件可能同时有「已暂存」与「未暂存」两条记录。
- `GET /git/diff?repo=&path=&staged=`：单文件差异，响应 `{ "repo", "path", "diff", "truncated" }`。
  `staged=true` 看已暂存的改动。需要 `read`。
- `GET /git/log?repo=&limit=`：提交记录（limit 1–200），响应 `{ "repo", "commits", "total" }`。
  需要 `read`。
- `POST /git/stage`：body `{ "repo", "paths": [...] }`，把文件加入暂存区。
  响应 `{ "repo", "paths" }`。需要 `invoke:tools`。
- `POST /git/unstage`：body `{ "repo", "paths": [...] }`，把文件移出暂存区（内容不变）。
  需要 `invoke:tools`。
- `POST /git/commit`：body `{ "repo", "message", "include_unstaged"? }`，
  提交暂存区里的内容，响应 `{ "repo", "commit" }`。需要 `invoke:tools`。

写操作要 `invoke:tools`：它们会真的改动别人的仓库，权限档位和「调用工具」一致。

详见 [docs/features/tools/git-integration.md](features/tools/git-integration.md)。

## 网页爬虫（crawler）

**默认开启，可用 `CRAWLER_ENABLED=false` 关闭**。抓取由
`scripts/crawl_site.py` 子进程执行，产物写在 `CRAWLER_DATA_DIR/<tenant>/<job>`，
接口不接受输出路径。创建 / 取消需要 `write:agents`，查看 / 下载需要 `read`。

- `POST /crawler/jobs`：body `{ "urls": [...], "max_depth", "max_pages",
  "delay_seconds", "same_origin", "respect_robots" }`，返回 `202` 与任务。
  `urls` 1–10 条 http/https；`max_depth` 0–3；`max_pages` 1–200。
  非 `CRAWLER_ALLOW_PRIVATE` 时拒绝字面量私网地址；同租户活跃任务超限返回 `429`。
- `GET /crawler/jobs?limit=&offset=`：分页任务列表。
- `GET /crawler/jobs/{job_id}`：详情，含状态、`saved_count` / `failed_count` /
  `skipped_count`、`log_tail` 与 `files`。
- `POST /crawler/jobs/{job_id}/cancel`：请求取消；运行中的子进程被 terminate，
  已写出的文件保留。终态任务重复取消返回当前状态。
- `GET /crawler/jobs/{job_id}/files`：文件清单（path / size / modified_at）。
- `GET /crawler/jobs/{job_id}/files/{path}`：以 `application/octet-stream` 下载
  单个文件；`..` 与绝对路径被拒。

详见 [docs/features/tools/standalone-crawler.md](features/tools/standalone-crawler.md)。

## 后续版本

后续增加幂等键、任务取消；人工审批与按工具调用配额已落地
（[hitl.md](features/workflows/hitl.md)、[tool-call-quota.md](features/governance/tool-call-quota.md)）。

## 版本信息与更新检查

**只读**：这两个端点不做任何写操作，不下载、不替换、不落库。

- `GET /version`：现在跑的这个版本。`read` 权限。
  响应 `{ "version", "commit", "build_time", "api_version", "source", "ws_enabled" }`。
  `source` 取 `env`（构建期注入）/ `git`（源码形态读 git）/ `default`；
  取不到 commit 时是 `"unknown"`——**不是错误**（镜像里没有 `.git` 是常态）。
  `ws_enabled` 是部署属性（WS 网关开没开），前端据此决定聊天走 WS 还是 SSE。
- `GET /version/update`：有没有新版本。`read` 权限。
  响应 `{ "checked", "update_available", "current_version", "latest_version", "message" }`。
  `update_available` 是**三态**：`true` 有更新、`false` 已是最新、
  `null` **没查成**（未启用 / 没配地址 / 外网不通 / 发布源没给版本号）。
  「没查成」与「查了确实没有更新」是两回事，混成布尔会在断网时骗人。

更新检查**默认关闭**（`UPDATE_CHECK_ENABLED=false`），关着时一次外部请求都不发；
开启后结果按小时缓存。检查失败一律降级成「无法检查」，不报错。

**不做「下载并替换二进制」**：docker 形态下的更新方式是拉新镜像。

详见 [docs/features/operations/version-and-update-check.md](features/operations/version-and-update-check.md)。

## 降级登记表

部署级能力降级（依赖没装、密钥没配）的只读快照。**不联网、不写库**，
单个探测失败记为 `unknown`，不让整张表 500。

- `GET /operations/degradations`：当前部署级降级快照。`read` 权限。
  响应 `{ "generated_at", "summary": { "total", "available", "degraded", "disabled", "unknown" },
  "capabilities": [{ "id", "area", "label", "status", "reason", "fix", "location" }] }`。
  `status` 四态：`available` / `degraded`（缺依赖或配置，**需要动作**）/
  `disabled`（刻意关闭，不是故障）/ `unknown`（探测本身失败）。
  **不放进 `/health`**：没装 Pillow 的实例照样健康，不该被编排系统重启。

详见 [docs/features/operations/graceful-degradation.md](features/operations/graceful-degradation.md)。

## 工具目录（catalog）

按场景把工具名打包，「一键」绑到 Agent 上。目录**不引入执行语义**——
应用之后跑的还是原来那条路：Agent 绑定了哪些工具 → 工具网关校验 → 审计 → 执行。

- `GET /tool-catalogs`：列出本租户的工具目录（出厂目录在前）。`read` 权限。
  响应 `{ "items": [{ "id", "name", "description", "is_builtin", "tool_names", ... }] }`。
- `POST /tool-catalogs`：建一个自定义目录。`write:policy` 权限。
  body `{ "name", "description"?, "tool_names": [...] }`；
  引用了注册表里没有的工具名返回 **422**（不静默忽略）。
- `POST /tool-catalogs/{catalog_id}/apply`：把目录绑定到某个 Agent。`write:agents` 权限。
  body `{ "agent_id" }`。**覆盖**语义：绑定后该 Agent 的工具集就是目录里这批工具。
  响应 `{ "agent_id", "catalog_id", "tool_names" }`。
- `DELETE /tool-catalogs/{catalog_id}`：删一个自定义目录（出厂目录不可删 → 422）。
  `write:policy` 权限。返回 204。

⚠️ `agents.tool_names` 为空 = **不额外限制**（不是「一个工具都不能用」）：
老 Agent 没绑过工具，但它们照常能用全部已启用工具，放行与否由策略决定。
目录里有的工具如果策略不放行，模型依然看不到它——目录不绕过治理。

应用目录会改 Agent 的行为，单独写审计 `tool_catalog.apply`。

默认关闭（`TOOL_CATALOG_ENABLED=false`）时端点返回 404。

详见 [docs/features/tools/tool-catalog.md](features/tools/tool-catalog.md)。

## 模型预设与能力

- `GET /models/presets`：内置的提供商预设清单（单一事实源，前端不再硬编码）。
  `read` 权限。响应
  `[{ "id", "name", "base_url", "kind", "protocol", "auth_style", "models": [...], "capabilities": {...}, "reasoning": {...} }]`。
  **不含任何凭据字段**。
- `GET /models/providers`、`PUT /models/providers/{id}`：目录库里的供应商记录，
  响应与请求都带 `capabilities`（能力标记：vision / embedding / rerank / adapter / mode / effort）。
  **PUT 时省略 `capabilities` = 不改能力**（否则改一次供应商就把能力清空了）。

目录库里的能力**优先于**环境变量 `MODEL_CAPABILITIES`；环境变量那条路径的行为不变。

## 本地模型下载（Ollama）

- `GET /model-downloads`：下载任务列表（可按 `kind` / `status` 过滤）。`read` 权限。
- `POST /model-downloads`：排一个下载任务。`write:policy` 权限。
  body `{ "model_name", "kind": "ollama" }`；返回 **202** 与任务记录。
- `GET /model-downloads/{job_id}`：单个任务。`read` 权限。跨租户 404。
- `POST /model-downloads/{job_id}/retry`：重试一个失败任务。`write:policy` 权限。
  任务不是 `failed` 状态时返回 409；重试会递增 `attempts`。
- `GET /model-downloads/ollama/models`：本机已装的模型清单。**平台超管**权限。
- `DELETE /model-downloads/ollama/models?name=`：删一个已装模型。**平台超管**权限。返回 204。
- `GET /model-downloads/onnx/models`：ONNX 模型目录（一个子目录 = 一个模型）。**平台超管**权限。
  每项含 `name` / `directory` / `model_path` / `tokenizer_path` / `size_bytes` /
  `active` / `usable` / `problems`（缺文件、空文件、目录名不合法）。
- `DELETE /model-downloads/onnx/models?name=`：删一个 ONNX 模型目录。**平台超管**权限。返回 204；
  **正在使用的模型 409**，非法名字 422，不存在 404。删之前会写审计（含释放字节数）。

ONNX 目录**没有下载端点**：模型与许可证由部署方自己放进
`KNOWLEDGE_ONNX_MODELS_DIR`；选哪个模型由 `KNOWLEDGE_ONNX_MODEL_NAME`
（可走运行时配置）决定，见 [onnx-embedding-backend.md](features/models/onnx-embedding-backend.md) §3.6。

任务状态机：`pending → running → succeeded / failed`。
任务持久化在库里——进程重启后没做完的还在，下一轮询接着做。

默认关闭（`MODEL_DOWNLOAD_WORKER_ENABLED=false`）时端点返回 404。

详见 [docs/features/models/ollama-model-management.md](features/models/ollama-model-management.md)。

## 首启向导

- `GET /setup/status`：**免认证**。系统初始化了没有。
  响应 `{ "initialized", "bootstrap_password_is_default", "auth_enabled", "app_name", "password_login_available" }`。
  `bootstrap_password_is_default` 为真表示当前口令还是出厂默认，前端据此强制改密。
- `POST /setup/admin`：**免认证**，但**仅当未初始化时可调用**。
  body `{ "username"?, "password" }`；成功返回 **201** 与一个会话
  （`{ "access_token", "token_type", "expires_at" }`），不用再登录一次。
  已初始化 → **409**；弱密码（<8 位）→ **422**。

⚠️ 这两个端点走不到 `get_principal`——首启时系统里还没有任何凭据。
所以「仅当未初始化时可调用」这条判定就是它们的全部防线，
少判一次就是未授权提权。

详见 [docs/features/operations/first-run-setup.md](features/operations/first-run-setup.md)。

## OAuth 授权码登录 / LDAP 登录

两者签发与密码登录**相同**的 `sess_` 会话令牌：认证层只有一条解析路径。

- `GET /auth/methods`：**免认证**。登录页据此决定显示哪些入口。
  响应 `{ "password", "oidc", "oauth", "ldap" }`——**不泄露任何凭据**。
- `GET /auth/oauth/start`：**免认证**。返回授权链接与 `state`（有 TTL，防重放）。
  `next` 只允许站内相对路径（挡住 `//evil.com` 这类开放重定向）。
- `POST /auth/oauth/callback`：**免认证**。换 token、取 userinfo、
  按 `oauth_subject_field` 对齐身份、建/取用户与成员关系，返回会话。
- `POST /auth/ldap/login`：**免认证**。body `{ "username", "password" }`，
  绑定校验成功后返回会话。

默认关闭（`OAUTH_LOGIN_ENABLED` / `LDAP_ENABLED`）。

详见 [docs/features/governance/oauth-ldap.md](features/governance/oauth-ldap.md)。

## SSO Cookie 会话 + CSRF 防护

默认关闭（`COOKIE_SESSION_ENABLED=false`）。**开启后对所有端点生效**——
凭据优先级改为 **Authorization 头 > X-API-Key 头 > Cookie**。

- `POST /auth/password/login`：开关开时**额外**种下两个 cookie：
  `session`（`HttpOnly`）与 `csrf_token`（**非 HttpOnly**）。响应体里的
  `access_token` **照旧保留**。
- `POST /auth/password/logout`：吊销会话并清掉两个 cookie。
- 其余端点行为不变，只是多一条凭据来源。

**CSRF 规则**：只有「凭据来自 cookie」的请求才校验，且只校验写方法
（POST/PUT/PATCH/DELETE）：

| 请求 | 结果 |
|---|---|
| Authorization 头 / X-API-Key 头认证 | **不校验**（SDK / CLI 不被挡住） |
| cookie 认证 + GET/HEAD/OPTIONS/TRACE | 不校验 |
| cookie 认证 + 写方法 + `X-CSRF-Token` 与 `csrf_token` cookie 一致 | 放行 |
| cookie 认证 + 写方法 + 缺头 / 头不一致 | **403** |

前端：所有请求带 `credentials:"include"`；写方法从 `document.cookie` 读
`csrf_token` 放进 `X-CSRF-Token` 头（GET 不加——加了会触发 CORS 预检）。

`COOKIE_SECURE` 默认 false（本地 http 调试时 Secure cookie 存不住）；
生产走 https 反代时置 true。

详见 [docs/features/governance/cookie-session.md](features/governance/cookie-session.md)。

## 会话历史版本化

会话在某一时刻的**完整消息快照**可回溯、可回滚。

- `GET /conversations/{conversation_id}/versions`：版本列表。`read` 权限。
  响应 `{ "items": [{ "id", "conversation_id", "version", "message_count", "source", "label", "run_id", "created_by", "created_at" }] }`
  ——**列表不含快照全文**。
- `GET /conversations/{conversation_id}/versions/{version}`：版本详情。`read` 权限。
  = 列表项 + `{ "snapshot": [{ "role", "content", "created_at" }], "summary", "summary_message_count" }`。
- `POST /conversations/{conversation_id}/versions`：手动存一版。`write:agents` 权限。
  body `{ "label"? }`；返回 **201** 与版本项。
- `POST /conversations/{conversation_id}/versions/{version}/restore`：**按快照恢复**。
  `write:agents` 权限。响应 `{ "conversation", "message_count", "version", "restored_from" }`。

⚠️ **恢复 = 用快照新建一个会话**（复用分叉的复制路径），**不覆写原消息表**——
覆写会破坏「历史即真相」与审计哈希链。原会话不被修改。

版本号单调递增；默认保留最近 20 版（`CONVERSATION_VERSION_RETENTION`，`<=0` 关闭版本化）。
自动存版挂在助手消息落库之后，**一轮只写一版**，失败不拖垮主链路。

审计：`conversation.version.created` / `conversation.version.restored`（先审计后执行）。

详见 [docs/features/conversations/conversation-versions.md](features/conversations/conversation-versions.md)。

## 成员邀请

管理员不必事先知道对方的 IdP subject 就能把人拉进租户。

- `POST /invitations`：建邀请。`write:members` 权限。
  body `{ "email", "role"?, "provider"?, "expires_in_hours"? }`。
  响应里**一次性返回明文令牌**（数据库只存 SHA-256）。
- `GET /invitations`：列出本租户的邀请。`read` 权限。**列表不返回明文令牌**。
- `POST /invitations/{invitation_id}/revoke`：撤销。`write:members` 权限。返回 204。
- `POST /invitations/accept`：**接受邀请**——唯一不需要登录态的端点，
  靠**一次性令牌**自证身份。body `{ "token" }`。

重复接受、过期邀请都返回**明确的 4xx**（不是 500）。
接受后建的 `Membership.subject` 与登录时的身份**字面一致**。

⚠️ 邀请只能加入**发起邀请的那个租户**，不能借邀请跨租户。
审计：`membership.invite` / `membership.invite_accept`。

详见 [docs/features/governance/membership-invitations.md](features/governance/membership-invitations.md)。

## WebSocket 网关

**WebSocket 路由不进 OpenAPI**（FastAPI 的限制），所以这一节是唯一的契约来源。

- `WS /api/v1/ws/stream?token=<凭据>&conversation_id=<id>` —— 发消息 + 收事件的主通道。
  客户端发 `{"type": "message", "content": "..."}`，
  服务端把这次运行的事件**逐帧回吐**：
  `run.started` / `delta` / `tool.call` / `completed` / `error`。
  **断开只退订、不取消运行**（沿用现有 SSE 语义）。
- `WS /api/v1/ws/runs/{run_id}/events?token=<凭据>&after=<游标>` ——
  订阅已存在的 run；带 `after` 游标能拿到已落库事件。

⚠️ **凭据只能走 query**：浏览器的 `WebSocket` API 不能自定义请求头。
query 里的 token 会进 access log 与浏览器历史——**生产建议走一次性票据**
（本批不做票据）。文档里必须写清这个泄漏面。

握手阶段自己校验 Origin（用 `cors_origins` / `cors_origin_regex`）：
不校验的话任意站点可对本机 WS 发起连接。
关闭码：`1008`（策略拒绝 / Origin 不符）、`4401`（未认证）、`4403`（无权限）。

⚠️ WS **自己管租户 contextvar**：`RequestContextMiddleware` 是纯 ASGI，
`scope["type"] != "http"` 直接透传 → WS 没有 request_id / 访问日志 / OTel span，
租户 contextvar 也不会 reset（不 reset 会串租户）。

默认关闭（`WS_ENABLED=false`），关闭时握手直接 `close(1008)`。

详见 [docs/features/integrations/ws-gateway.md](features/integrations/ws-gateway.md)。

## 受控命令控制台（终端）

白名单命令，不是任意 shell。`; | & ` $ > <` 与换行一律 422；
逐 token `shlex.quote` 后再交给执行器，用户原文不直接进 shell。

- `GET /terminal/commands`：白名单与上限。`read` 权限。
  响应 `{ "commands": [...], "allowed_commands": [...], "max_timeout_seconds",
  "max_command_chars", "sessions_enabled" }`——`sessions_enabled` 是部署属性，
  前端据此决定要不要显示会话入口。
- `POST /terminal/exec`：执行一条命令。`write:agents` 权限。
  body `{ "command", "timeout_seconds"? }`（超时 0.5–10 秒）；
  响应 `{ "command", "status", "exit_code", "stdout", "stderr",
  "stdout_truncated", "stderr_truncated", "duration_ms", "image" }`。

⚠️ **危险选项一律 422**：白名单命令的某些选项会让它「替我们干别的」——
`find -exec` / `-execdir` / `-ok` / `-okdir`（执行任意程序）、`-delete`（删文件）、
`-fprintf` / `-fprint` / `-fls`（写文件）、`sort -o` / `--output`（写文件）。
`find . -exec touch pwned +` 里一个被禁字符都没有，光靠字符黑名单拦不住。

### 终端会话（默认关闭）

`TERMINAL_SESSIONS_ENABLED=false` 时下面这些端点返回 **404**。

- `POST /terminal/sessions`：建会话。`write:agents` 权限。返回 **201** 与
  `{ "id", "created_at", "last_active_at", "expires_at", "idle_expires_at",
  "cwd", "commands", "workspace_bytes", "status" }`。
- `GET /terminal/sessions`：本租户的会话列表。`read` 权限。响应 `{ "sessions": [...] }`。
- `GET /terminal/sessions/{session_id}`：会话详情 + 最近命令历史。`read` 权限。
- `POST /terminal/sessions/{session_id}/exec`：在会话里执行一条命令。`write:agents` 权限。
  body 与 `POST /terminal/exec` 相同；响应多 `session_id` 与 `cwd`。
- `GET /terminal/sessions/{session_id}/files`：会话工作区的文件清单。`read` 权限。
  响应 `{ "session_id", "files": [{ "path", "size", "is_dir" }] }`。
- `DELETE /terminal/sessions/{session_id}`：关会话并回收工作区。`write:agents` 权限。返回 204。

会话是**进程内**状态：不建表，后端重启即失效。硬 TTL 10 分钟 + 空闲 5 分钟回收，
每租户最多 4 个会话，单会话最多 200 条命令。会话工作区是服务端临时目录
（容器内可写），**不挂任何用户指定的宿主路径**，会话结束即删。

审计：`terminal.exec` / `terminal.session.create` / `terminal.session.exec` /
`terminal.session.close`，allow 与 deny 都记。

详见 [docs/features/tools/terminal.md](features/tools/terminal.md)。

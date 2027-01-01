# 数据模型

<!-- acceptance: audit-anchor-incremental status: planned -->
验收状态：**审计锚点的增量校验（现在仍是全量重算）**（[验收证据](acceptance/evidence/audit-anchor-incremental.md)）

## V0.1
- Agent：id、name、description、system_prompt、model、created_at、updated_at。
- Conversation：id、agent_id、title、mode（ask/plan/craft）、summary（历史摘要）、summary_message_count（已覆盖条数）、created_at、updated_at。
- Message：id、conversation_id、role、content、created_at。

关系：Agent 1:N Conversation；Conversation 1:N Message。

## V0.2 工具治理
- ToolDefinition：id、name（唯一）、description、input_schema（JSON Schema）、permissions、timeout_seconds、execution_type、config、enabled、read_only、created_at、updated_at。

`execution_type`：`builtin`（平台内建实现）/ `mcp`（转发已声明的 MCP 服务器）/
`executor`（Docker 隔离执行）。`config` 在 MCP 场景下形如
`{"server": "<已声明的服务器名>", "tool": "<远程工具名>"}`——只存服务器名，
启动命令留在环境变量里；executor 场景下形如
`{"runtime": "shell|python", "image": "<镜像>", "command_argument": "command"}`，
**不允许**存命令本体，命令只能来自调用参数。
- PolicyRule：id、agent_id（可空=全局）、tool_name（或 `*`）、effect（allow/deny）、priority、enabled、note、created_at。
- ToolInvocation：id、run_id、agent_id、conversation_id、tool_name、arguments、result、status、error_code、error_message、started_at、finished_at。
- AuditLog：id、run_id、request_id、actor、action、resource、decision、reason、detail、created_at，
  外加 `seq` / `prev_hash` / `entry_hash` 构成按租户的哈希链（只追加，ORM 拒绝改动）。

关键取舍：**ToolInvocation 与 AuditLog 不设外键**，避免随 Agent 删除而级联消失——
审计记录应当比业务数据活得久。`agent_id` 仅作为普通带索引列保存。

关系：Agent 1:N PolicyRule（agent_id 为空则是全局规则）。

## V0.2 运行时
- Run：id（即 run_id）、agent_id、conversation_id、key_id、status、model、iterations、tool_calls、prompt_chars、answer_chars、error_code、error_message、started_at、finished_at。
- ToolApproval：id、run_id、invocation_id、agent_id、conversation_id、tool_name、call_id、arguments、status（pending/approved/rejected）、decided_by、reason、created_at、decided_at。
- Run 增加 checkpoint（等待审批时的消息快照）与 checkpoint_iteration；ToolDefinition 增加 read_only 与 requires_approval。
- KnowledgeBase：id、name、description、embedding_model、chunk_count、created_at。
- KnowledgeDocument：id、knowledge_base_id、name、content、chunk_count、created_at。
- KnowledgeChunk：id、knowledge_base_id、document_id、seq、text、embedding（JSON 向量）、created_at。
- Memory：id、agent_id（可空=租户级）、content、tags、source_conversation_id、created_at、updated_at。
- CronJob：id、agent_id、conversation_id（可空，为空时首次执行新建会话）、name、prompt、
  schedule（5 段 cron，UTC）、enabled、next_run_at、last_run_at、last_status、last_error、created_at、updated_at。
- RunEvent：id、run_id、seq、type、payload（JSON）、created_at。追加写，不改。

`seq` 在单次运行内严格递增，便于还原执行顺序。事件类型：
`run.started`、`context.trimmed`、`model.request`、`model.response`、`tool.result`、`run.completed`、`run.failed`。

同样不建外键：事件寿命不依赖业务数据生命周期。

## V0.2 认证
- ApiKey：id、name（唯一）、key_prefix、key_hash（SHA-256，唯一索引）、role、enabled、created_at、last_used_at。

只存哈希；`key_prefix` 仅用于列表展示辨识，不参与鉴权。角色是全局的，
不做资源级授权；租户归属由 `tenant_id` 决定（见下文「多租户」）。

## V0.2 技能
- Skill：id、name（唯一）、description、instructions、enabled、created_at、updated_at。
- Agent.skill_names：引用的技能名列表（JSON）。

刻意用**名称**而不是外键：运行时按名称解析，缺失/停用就跳过，
避免改了技能就把历史 Agent 卡住；代价是重命名会断引用，因此写入时校验存在性。

## V0.3 执行产物
- ToolArtifact：id、tenant_id、invocation_id、run_id、tool_name、path（相对 output 的路径）、
  size_bytes、sha256、created_at。
  唯一约束 `(tenant_id, invocation_id, path)`；`invocation_id` 与 `run_id` 带索引。
- 新文件落在 `ARTIFACT_DIR/<tenant>/<conversation_id>/<invocation_id>/<path>`；历史文件保留旧布局，数据库索引记录其会话归属。
  删除记录不会自动删文件。

`path` 统一用 `/` 分隔；写入与读取都会校验它解析后仍在对应目录内，符号链接一律不读。
`size_bytes` / `sha256` 以宿主机重新读取的结果为准，执行器上报的清单只当索引。

## V1.0 工作流编排
- Workflow：id、name、description、spec（DSL：nodes / edges / output）、version、enabled、
  created_at、updated_at。`spec` 存的是**归一化后**的图：`next` / `then` / `else` 这类糖
  在建表前就展开成边表，执行器与渲染器读同一份形状。
- WorkflowExecution：id、kind（`agent_run` 线性三步 / `workflow_run` 节点图）、status
  （pending / running / waiting_approval / succeeded / failed）、step、workflow_id、
  current_node、node_outputs（节点 id → 产出）、payload、output、error_code、
  error_message、attempts、created_at、started_at、finished_at。

`payload` 里放三样东西：`input`（调用方给的）、`spec`（**开跑时冻结的 DSL 快照**）、
`node_state`（节点 id → `{status, port}`）。冻结快照是「昨天还好好的」能排查的前提：
改了定义不影响在跑的实例。

`node_state` 里被跳过的分支记为 `skipped` 而不是缺席——否则下游汇聚节点的
「前驱全部有结论」永远不成立。`step` 是已完成（含跳过）的节点数，只用于人读的进度。

`agent` 节点会自建会话（标题带执行 id 与节点 id），消息仍落 `messages`；
`run_id` 是确定性的 `wfx_{execution}_{node}`，续跑时据此判断节点是否已经跑过。

## 多租户
所有业务表（agents、conversations、messages、tool_definitions、policy_rules、
tool_invocations、tool_artifacts、audit_logs、api_keys、runs、run_events、skills、
memberships、workflows、workflow_executions、goal_plans）都有 `tenant_id`
（默认 `default`，带索引）。

它们都继承抽象映射基类 `TenantScoped`——租户过滤通过
`with_loader_criteria(TenantScoped, ...)` 精确作用于这些实体，而不会波及全局表。

- `Tenant`：id（slug）、name、status（active/disabled）、created_at、updated_at。
  **不**继承 TenantScoped——它就是隔离边界本身。
- 平台级全局表：`tenants`、内容审核策略模板（`guardrail_policy_templates` 及其版本
  快照 `guardrail_policy_template_versions`）**不**带 `tenant_id`、**不**继承
  TenantScoped——它们不属于任何租户。租户侧的行为由租户级的
  `guardrail_policy_template_overrides` 承载。全局表在
  `app/models/platform_global.py` 登记，结构性测试据此豁免并反查登记项是否仍然存在。
- `Membership`：(tenant_id, subject) 唯一，subject 与 `Principal.key_id` 对齐，
  带 role。用于按租户覆盖 IdP 声称的角色。

唯一约束从「全局唯一」改为「租户内唯一」：`tool_definitions` 与 `skills` 使用
`(tenant_id, name)`。`api_keys.name` 保持全局唯一，`api_keys.key_hash` 全局唯一
（一把密钥只属于一个租户）。

过滤由 `app/db/tenancy.py` 的 ORM 事件统一施加，不依赖每条查询自觉过滤。

## 目标计划（goal_plans）

目标驱动执行（阶段 / 任务树 / 阶段验收）的那份计划状态，落表一份最新快照，
作为**跨会话交接的锚点**：事件流（`run_events` 里的 `task.goal_plan`）是现场，
只属于那一次 run；新会话读不到它。

- `plan_id`：计划的**稳定身份**（相当于「一次持续任务的线程 id」）。
  审批续跑、跨会话交接都换 run，但计划是同一条，靠它认领。
- `conversation_id`：当前归属的会话；交接后指向新会话。
- `origin_conversation_id`：最初产生这份计划的会话，交接后也不变。
- `handoff_from` / `handoffs`：上一次交接的来源会话与交接次数。
- `plan`：计划本体 JSON（阶段 / 任务树 / 执行步骤 / 上限）。
- `status` / `stage_total` / `stage_passed`：进度，列表页不必反序列化整份计划。

详见 [features/agents/goal-driven-execution.md](features/agents/goal-driven-execution.md) §6.2。

## 企业化扩展

最初列为「未实现」的几张表都已落地：

| 表 | 用途 |
|---|---|
| `AgentVersion` / `AgentRelease` | 配置存档与发布快照（stable / canary，按会话粘性分流） |
| `Secret` | AES-256-GCM 加密的凭据，工具参数里用 `{{secret:名称}}` 引用 |
| `RunCost` | 每次运行的金额快照（整数微单位，含当时单价） |
| `ToolApproval` | HITL 人工审批的挂起与续跑（Checkpoint 复用 `Run.checkpoint`，不单独建表） |
| `Workflow` / `WorkflowExecution` | 工作流定义与节点级 checkpoint |
| `Team` / `TeamMember` | 多 Agent 协作的协调者与成员 |
| `User` / `PasswordSession` / `Preference` | 按人的身份、密码会话与偏好（多把密钥可绑同一个人） |
| `QuotaLimit` / `QuotaLedger` / `QuotaReservation` | 事前 token 配额（预留 → 结算） |
| `AbacRule` | 资源级授权规则（主体过滤 + 资源属性匹配 + allow/deny） |
| `ToolQuotaLimit` / `ToolQuotaUsage` / `ToolQuotaCharge` | 按工具调用次数配额（窗口计数 + invocation 幂等凭证） |
| `AuditAnchor` | 审计哈希链的外部锚定记录（自身也是一条 `prev_anchor_hash` 链） |

`agents` / `knowledge_bases` 还增加了 `owner_id` 与 `labels` 两列，作为 ABAC
的资源属性；见 [features/governance/abac.md](features/governance/abac.md)。

仍未实现：审计锚点的增量校验（现在仍是全量重算）。

另外注意：模型供应商清单与新建 Agent 的默认模型**不在这个库里**，
它们属于机器本地配置，存在 `.local/model-catalog.sqlite3`（见
[features/models/model-discovery.md](features/models/model-discovery.md)）。

多租户表应引入 tenant_id，并通过服务端鉴权与数据库约束双重隔离。PostgreSQL RLS 可作为纵深防御，不能只信任前端传来的 tenant_id。

# 已立项待开发清单（V1.1 / V1.2）

<!-- acceptance: planned-backlog-v12 status: implemented -->
验收状态：**9 项已全部实现**（[验收证据](../../acceptance/evidence/planned-backlog-v12.md)）

<!-- acceptance: workflow-general-nodes status: implemented -->
验收状态：**通用节点已落地**（[验收证据](../../acceptance/evidence/workflow-general-nodes.md)）

<!-- acceptance: guardrails-http-classifier status: planned -->
验收状态：**第三方 HTTP 分类器未接**（[验收证据](../../acceptance/evidence/guardrails-http-classifier.md)）

> 本文是**计划**，不是实现说明。下面这些能力此前在各自文档里被列为「明确不做」；
> 现在按产品决定转为「要做」，在实现前先在这里定清目标、设计取舍与验收口径，
> 避免动工时才发现边界没人拍板。
>
> 状态标记：📋 已立项（未动工）/ 🚧 进行中 / ✅ 已完成。
> 每项完成时，把状态改掉，并在对应功能文档里补实现说明与提交号。

## 0. 总览与排序

| # | 能力 | 批次 | 依赖 | 风险 |
|---|---|---|---|---|
| 1 | 审批超时自动拒绝 | V1.1 ✅ 已实现 | 无 | 低 |
| 2 | 多级审批（串行审批链） | V1.1 ✅ 已实现 | #1 同一套生命周期 | 中 |
| 3 | 专家头像 | V1.1 ✅ 已实现 | 存储后端（已有） | 低 |
| 4 | 表达式能力增强 + 沙箱脚本节点 | V1.1 ✅ 已实现 | 隔离执行器（已有） | 中高 |
| 5 | 专家市场发布 | V1.2 ✅ 已实现 | 技能包 / 插件市场（已有）、签名体系（新） | 中 |
| 6 | 通用流程引擎（画布之外） | V1.2 ✅ 已实现 | #4、工作流 DSL | 高 |
| 7 | 跨租户 impersonation | V1.2 ✅ 已实现 | 平台超管（已有）、审计锚定（已有） | 高 |
| 8 | 语义缓存 | V1.2 ✅ 已实现 | embedding 能力（本地哈希向量已有） | 中高 |
| 9 | Prompt 防火墙 / 内容审核 | V1.2 ✅ 已实现 | 无（规则引擎 + 模型 rail 已接；第三方 HTTP 分类器未接） | 中 |

排序原则：

1. 先做**同一子系统内**的补齐（#1、#2 都是审批生命周期）；
2. 先做**不引入新信任边界**的（#3、#4 的执行仍落在既有沙箱）；
3. 市场与流程引擎依赖内容/节点协议，放后面；
4. impersonation、语义缓存、防火墙都改变「谁能看到什么/模型看到什么」，
   必须先有审计与配额底座（已具备）再动。

## 1. 审批超时自动拒绝（✅ 已实现）

> 实现说明见 [hitl.md](../workflows/hitl.md) §3.5。`APPROVAL_TTL_SECONDS` 默认 86400，
> 后台循环 `APPROVAL_SWEEP_TICK_SECONDS` 回收；到期写 `tool.approval.expired`
> 审计、运行 `failed/approval_expired`。测试：`test_approval_flows.py`。

**现状**：[hitl.md](../workflows/hitl.md) 明确「待审批会一直挂着」。`ToolApproval` 没有过期时间，
运行检查点会永久停在 `pending_approval`。

**目标**：待审批在 `APPROVAL_TTL_SECONDS`（默认 86400）后自动转为 `expired`，
运行以 `approval_expired` 失败并落检查点；结果可查询、可审计、可配置。

**设计**：

- `ToolApproval` 增加 `expires_at`、`resolved_at`、`resolution`（approved / rejected /
  expired）；建表时写 `expires_at = now + TTL`。
- 后台循环（与配额回收同构）扫描 `status=pending AND expires_at < now`，
  用**条件 UPDATE** 抢占（避免和人工审批并发双写），逐条：
  1. 标记 `expired`；
  2. 把对应 `Run` 标为 `failed`，`error_code=approval_expired`；
  3. 写 `tool.approval.expired` 审计。
- 超时是**拒绝**不是删除：审批记录保留，运行失败可追溯。
- 配置：`APPROVAL_TTL_SECONDS`、`APPROVAL_SWEEP_ENABLED`、`APPROVAL_SWEEP_TICK_SECONDS`。
- 边界：只对「等待人工审批」的工具调用生效；已批准/已拒绝的不再改。

**验收**：把 TTL 调到 1 秒，挂起后跑一轮 sweep → 审批 `expired`、运行 `failed`、
审计有 `tool.approval.expired`；并发人工批准与 sweep 只有一个生效。

## 2. 多级审批（✅ 已实现）

> 实现说明见 [hitl.md](../workflows/hitl.md) §3.5。新增 `ApprovalFlow` / `ApprovalFlowStep` /
> `ToolApprovalDecision`，`ToolApproval` 带步骤快照与 `current_step`；
> 工具与策略规则都可引用流程。串行、deny 即终止、每步独立授权与审计。

**现状**：[hitl.md](../workflows/hitl.md) 明确「一个人批了就算通过」。

**目标**：一个工具可配置串行审批链（例如「直属主管 → 安全负责人 → 平台超管」），
**全部通过**才执行，任一步拒绝即失败；每步都要留审计与意见。

**设计**：

- 新表 `approval_flows`（name、tenant、steps JSON 或子表）与
  `approval_flow_steps`（seq、required_roles、required_user_ids、title）。
- `ToolDefinition` / `PolicyRule` 增加 `approval_flow_id`：工具级默认，策略级可覆盖。
- `ToolApproval` 扩展为「一次审批实例」：`flow_id`、`current_step`、`status`
  （pending / approved / rejected / expired），子表 `approval_decisions`
  （step、actor、decision、comment、created_at）。
- 运行时语义：`requires_approval` 命中后，按 flow 建实例并停在第一步；
  每次批准只推进 `current_step`，最后一步通过才把检查点续跑；
  任一步拒绝 → 运行 `failed`，`error_code=approval_rejected`。
- 兼容：没有 flow 的工具保持「单人审批」＝只有一步的 flow，旧数据无感。
- 权限：每一步的审批人按 `required_roles` / `required_user_ids` 校验；
  平台超管可代批但审计记 `on_behalf_of`。
- 边界：**串行**，不做并行会签；不做「或签」（任一通过即可）——需要时用单步多角色，
  语义是「这些角色里任一人可批」。不做审批转交。

**验收**：两步 flow，第一步批完仍 `pending`，第二步批完才执行；第二步拒绝 → 运行失败；
非授权角色批准 → 403；全链路审计可还原每一步。

## 3. 专家头像（✅ 已实现）

> 实现说明见 [agent-avatars.md](../agents/agent-avatars.md)。只收 PNG/JPEG/WebP（魔数 +
> Pillow 解码 + 边长上限），文件进 StorageBackend，`ETag` 用内容 SHA；
> 没有头像时回退 DiceBear。测试：`test_agent_avatar.py`。

**现状**：[agent-templates.md](../agents/agent-templates.md) 明确「emoji 已经够用，不做头像」。

**目标**：Agent / 专家包可以带一张头像；没有头像时仍用 emoji 兜底。

**设计**：

- 文件进 `StorageBackend`：`avatars/<tenant>/<agent_id>/<sha256>.<ext>`，
  数据库只存 `avatar_key` + `content_type` + `size` + `sha256`。
- 接口：`PUT /agents/{id}/avatar`（multipart，`write:agents`）、
  `GET /agents/{id}/avatar`（`read`）、`DELETE`。
- 格式白名单：PNG / JPEG / WebP；**不收 SVG**（可执行脚本 / XSS）；
  上限 256 KB；服务端按魔数校验，不信任 filename。
- 头像属于**呈现层**：不进 AgentVersion 快照、不影响运行；随 Agent 删除清理。
- 前端：头像上传与裁剪（方形），列表与聊天页回退顺序 `avatar → emoji → 首字母`。
- 边界：不做图床、不做外链 URL（避免 SSRF 与隐私泄露）、不做批量导入。

**验收**：上传 PNG 后列表/聊天页显示；上传 SVG 或 300 KB 文件 422；
跨租户读取 404；删除 Agent 后存储文件被清理。

## 4. 表达式能力增强 + 沙箱脚本节点（✅ 已实现）

> 实现说明见 [workflow-expressions-and-script.md](../workflows/workflow-expressions-and-script.md)。
> 表达式仍是 AST 白名单 + 必定停机；script 节点在隔离执行器里跑 Python，
> 默认需审批、有超时/资源上限、默认禁网。测试：`packages/workflow-dsl/tests/test_expressions.py`、
> `test_workflow_script.py`。

**现状**：[workflow-dsl.md](../workflows/workflow-dsl.md) §7 明确「不做图灵完备」「节点只能调
Agent 和工具」。这挡住了真实流程里的数据整形、条件聚合与自定义计算。

**目标**：分两层，**不要**把图灵完备塞进进程内表达式求值：

1. **表达式层（保持可判定、必定停机）**：在现有比较/布尔/四则之上，增加
   - 字符串函数：`len` / `contains` / `startsWith` / `endsWith` / `slice` / `lower` / `upper` / `trim`
   - 集合字面量与索引：`[a, b, c]`、`items[0]`、`len(items)`
   - 对象字段访问：`result.answer`（只读，白名单键）
   - 三元、`&&` / `||` 短路
   - **无循环、无递归、无赋值**——表达式仍保证终止，适合分支/映射等高频场景。
2. **脚本节点（受控图灵完备）**：新增 `script` 节点，代码在**隔离执行器**里跑
   （Docker / gVisor），不在后端进程内 `eval`。
   - 输入：上游节点输出（JSON）；输出：约定 JSON；
   - 资源上限：CPU / 内存 / 墙钟（默认 10s）/ 输出大小，全部复用
     `EXECUTOR_*`；
   - 语言：先支持 Python（镜像已存在），JS 后补；
   - 治理：脚本节点默认**需要审批**（`requires_approval`），且必须显式开启
     `WORKFLOW_SCRIPT_NODE_ENABLED`。

**取舍**：图灵完备 = 可能不终止。唯一安全的做法是把它关进有超时和资源上限的
沙箱，并让它成为**显式审批**的动作；进程内表达式永远保持可判定。

**验收**：表达式函数单测（含非法访问拒绝）；脚本节点在超时/超内存时被杀并返回
`executor_error`；未开启开关时节点校验期就拒绝；审批未通过不执行。

## 5. 专家市场发布

> 当前实现见 [expert-market.md](../agents/expert-market.md)。本地 JSON 包支持发布、签名校验、
> 安装、原地升级与卸载，市场按租户隔离。下文为原始设计。

**现状**：[agent-templates.md](../agents/agent-templates.md) 明确「模板随代码发布，不做市场」；
[octop-feature-inventory.md](octop-feature-inventory.md) 把「专家市场」列为不建议照搬。

**目标**：专家包（角色 + 技能 + 子代理 + 知识库 + 欢迎语/快捷提示）可以打包、
发布、安装、升级、卸载；市场先是**本地目录**，后接远端 registry。

**设计**：

- 包格式复用技能包：`manifest.json`（name、version、description、author、
  min_platform_version、agents/skills/knowledge 清单、sha256）+ 资源目录。
- 新表：`expert_packages`（逻辑包）、`expert_package_versions`（版本 + 校验和 +
  签名）、`expert_installations`（租户装了哪个版本）。
- 发布：平台超管把包写入市场目录（本地目录 / zip 上传）；**签名**用 ed25519，
  公钥内置；未签名包只能装到「开发模式」。
- 安装：租户 admin 安装 → 落成普通 Agent / Skill / KnowledgeBase 行（与模板
  一键创建同一条路径），记录来源与版本，便于升级与卸载。
- 升级：只在租户未改动过被管理资源时自动升级；改过则提示「分叉」，
  不覆盖用户内容。
- 边界：包内**不含可执行代码**（只有提示词、技能文本、知识文档）；需要代码的
  走插件协议 / 执行器，不混进专家包。不做跨租户内容分发网络、不做付费。

**验收**：打包→发布→另一租户安装→Agent 可用；篡改包被校验和/签名拒绝；
升级不覆盖用户改过的 Agent；卸载只删「未被用户改过」的资源。

## 6. 通用流程引擎（✅ 已实现）

> 实现说明见 [workflow-general-nodes.md](../workflows/workflow-general-nodes.md)。新增
> `http` / `form` / `delay` / `subflow` 四类节点，仍走同一个 `advance()` 与
> checkpoint；HTTP 默认拒绝私网、不跟随跳转；form/delay/subflow 复用
> 挂起-续跑模型。测试：`test_workflow_general_nodes.py`。

**原现状**（实现前）：工作流 DSL 只有六类节点（agent / tool / branch / loop / approval / noop），
HTTP / 脚本 / 人工填表节点当时不在计划内；现已落地，见上文的实现说明。

**目标**：节点可插拔，支持 HTTP、脚本、人工表单、等待/定时、子流程；
**仍然保留**确定性重放与节点级 checkpoint。

**设计**：

- 抽象 `NodeExecutor` 协议：`validate(config)` / `run(ctx, config)` / `resume(ctx, state)`；
  节点类型注册表 + 版本号，DSL 里写 `type: "http"` 与 `type_version`。
- 新增节点：
  - `http`：方法/URL/headers/body（支持模板），出网走执行器网络白名单，
    禁止访问元数据地址；响应截断与超时。
  - `script`：见 #4。
  - `form`：挂起运行，等人工填写 JSON（复用审批的挂起/续跑骨架）。
  - `delay`：定时续跑（`resume_at`），依赖调度器。
  - `subflow`：调用另一条已发布流程，深度上限与循环检测。
- 定义版本化：`workflow_definitions.version` + 不可变快照；执行绑定定义版本，
  改定义不影响在跑实例（与 Agent 版本同一思路）。
- 边界：**不做**通用 BPMN、不做并行网关（先线性 + 分支 + 循环）、不做跨租户子流程、
  不做任意 Python 插件热加载（节点类型必须随代码发布）。

**验收**：HTTP 节点被网络策略拒绝时运行失败可重试；form 节点挂起→提交→续跑；
delay 到点续跑；子流程深度超限被拒；旧定义版本仍可重放。

## 7. 跨租户 impersonation

> 当前实现见 [impersonation.md](../governance/impersonation.md)。授权作用于目标租户，
> 认证后的读写请求均留审计记录。下文为原始设计。

**现状**：[admin-console.md](../governance/admin-console.md) 明确「不给超管以某个租户身份登录」。

**目标**：平台超管在**受控、限时、全审计**的前提下，以某租户/某人的身份排查问题；
不是「静默切换租户」。

**设计**：

- 新表 `impersonation_grants`（grantor、target_tenant、target_user、reason、
  expires_at、mode: read_only|read_write、revoked_at）与
  `impersonation_sessions`（token_hash、grant_id、started_at、ended_at、ip/ua）。
- 流程：平台超管显式申请（必须填原因，默认 30 分钟、最长 8 小时）→ 生成一次性
  `imp_` 令牌 → 客户端用它请求；每次请求解析出
  `Principal{ effective_tenant, impersonator }`。
- 限制：
  - 不能 impersonate 平台超管；
  - 不能改自己的授权；
  - `read_only` 模式拒绝一切写操作；
  - 令牌不可续期，过期/撤销即时生效；
  - UI 顶部常驻横幅「正在以 X 身份操作」；
  - 所有请求审计同时记 `actor=key:<impersonator>` 与 `effective_principal`，
    并打 `impersonation` 标记；写操作额外记 `impersonation.write`。
- 边界：不做「无痕」；不做跨租户批量操作；不做长期服务账号。

**验收**：授权后读请求按目标租户过滤；写请求在 read_only 下 403；过期后 401；
审计能回答「谁在什么时候以谁的身份做了什么」。

## 8. 语义缓存（✅ 已实现）

> 实现说明见 [semantic-cache.md](../models/semantic-cache.md)。按 Agent opt-in + 全局开关；
> 只缓存无工具/无记忆/无附件/无图片的运行；配置指纹（模型 + 实际 system prompt）
> 保证改提示词/技能后自然失效。测试：`test_semantic_cache.py`。

**现状**：[ai-gateway.md](../models/ai-gateway.md) 明确不做语义缓存（命中率低、失效语义复杂）。

**目标**：对**确定性高、无工具、无检索**的请求做相似度缓存，降低重复问答成本；
默认关闭、按 Agent 开启、命中率与节省可观测。

**设计**：

- 新表 `semantic_cache`：tenant、agent_id、model、prompt_hash、embedding、
  response、created_at、expires_at、hit_count。
- 只缓存满足全部条件的运行：
  - 没有工具调用、没有知识库/记忆注入、没有附件；
  - `temperature <= 0.2`；
  - 最终回答（不是流式中间态）。
- 检索：同租户 + 同 Agent + 同 model + 未过期，余弦相似度 ≥
  `SEMANTIC_CACHE_THRESHOLD`（默认 0.97），取最高分；命中写 `cache.hit` 审计/指标。
- 失效：模型变更、系统提示词变更、技能绑定变更、TTL 到期 → 不命中；
  提供 `DELETE /agents/{id}/semantic-cache` 手动清空。
- **租户隔离是硬要求**：查询必须带 `tenant_id`，跨租户永不命中。
- 边界：不做跨 Agent 复用、不做流式缓存、不做「缓存工具结果」、不做写入回填。

**验收**：相同问题第二次命中并返回缓存；temperature 0.7 不缓存；换模型不命中；
跨租户不命中；TTL 到期不命中；指标能看到命中率与估算节省。

## 9. Prompt 防火墙 / 内容审核（✅ 已实现）

> 实现说明见 [guardrails.md](../governance/guardrails.md)。租户级 policies + events；
> input 在调模型前、output 在落库前检查；存在 output 策略时流式先缓冲，
> 拦截不会先漏出文本。规则引擎之外已接入模型 rail（走统一网关，按 rail 固定
> 模型 / 超时 / 失败策略）与 grounding rail；**第三方 HTTP 分类器仍未接**。
> 测试：`test_guardrails.py`、`test_rails_pipeline.py`、`test_policy_documents.py`、
> `test_rail_extensions.py`、`test_guardrail_eval_suite.py`。

**现状**：[ai-gateway.md](../models/ai-gateway.md) 明确不做（「属于安全域，与配额/路由混在一起
会让两层都不可测」）。

**目标**：独立的 guardrail 层，对**输入**（用户消息、附件文本、工具结果）与
**输出**（模型回复）做规则 + 可选分类器检查，支持 block / redact / log。

**设计**：

- 新表 `guardrail_policies`（tenant、direction: input|output、rules JSON、
  action: block|redact|log、enabled）、`guardrail_events`（命中规则、动作、
  摘要哈希，不存原文）。
- 规则引擎：内置 PII（手机号/身份证/银行卡）、密钥模式（`oak_`、AWS key 等）、
  自定义正则；可选外部分类器（HTTP，超时降级）。
- 位置：`agent_runtime` 组装请求前、模型返回后；流式输出按窗口缓冲，
  命中即中断并返回 `guardrail_blocked`。
- 模式：`fail_open`（分类器不可用时放行，记录）与 `fail_closed`（拒绝），
  按租户配置；默认 `fail_open`，因为这是「增强」不是「准入」。
- 审计只记规则名、方向、动作、内容哈希与长度，**不记原文**。
- 边界：不是 DLP 全量方案；不做图片 OCR 审核；不做跨租户共享规则；
  不替代工具策略与网络白名单。

**验收**：输入命中自定义正则被 block；redact 把手机号替换为 `[REDACTED]` 且审计
不含原文；分类器超时按 fail_open 放行并记录；流式输出命中即停。

## 10. 共同约束（所有批次）

- **默认关闭**：新能力一律 opt-in（配置项或租户开关），升级不改变现有行为。
- **先审计后生效**：凡是「代表别人操作 / 改变模型看到什么 / 执行任意代码」的能力，
  必须先落审计再执行，失败也要留痕。
- **租户隔离不例外**：缓存、市场、impersonation、guardrail 都必须带 `tenant_id`，
  跨租户一律 404/不命中。
- **可回滚**：新表/新列用 Alembic 迁移；新节点类型与包格式带版本号；
  关闭开关即可回到旧行为。
- **文档同步**：实现落地时把对应功能文档的「明确不做」改为指向本文的实现说明，
  并在这里把状态改为 ✅。

## 11. 完成定义（DoD）

每项完成需要同时满足：

1. 迁移 + 模型 + 服务 + API + 前端（若涉及界面）；
2. 单测覆盖正常路径、权限、租户隔离、失败与超时；
3. 文档（本文件状态 + 对应 feature 文档的实现说明 + `features/README.md` 索引）；
4. 默认关闭时对现有回归零影响（全量测试通过）；
5. 管理动作有审计，敏感能力有配额或超时上限。

# 企业信息保密需求文档（PRD）

> 状态：**P0 已实现，P1 大部分已落地；P2 部分落地**（默认关闭）
> P2 已做：本地 KMS/KEK 信封加密 + 版本轮换双读、备份落盘加密、下载响应水印令牌、
> 预览层可见水印、文本/OOXML/PNG/PDF 文件级不可见水印、规则/LLM 分级建议；
> 未做：真实云 KMS/HSM 对接、抗重编码/抗截图的取证级水印、专用 ML 分类模型
> 目标版本：P0 进 V0.5，P1 进 V0.6，P2 待排期
> 关联文档：[安全基线](../../security.md)、[ABAC](abac.md)、[Secret 管理](secrets.md)、
> [内容审核](guardrails.md)、[审计外部锚定](audit-anchoring.md)、[子代理与团队](../agents/subagents.md)

## 1. 问题

企业把三类资产交给平台，平台因此同时是价值中心和泄密面：

| 资产 | 载体 | 泄露后果 |
|---|---|---|
| 知识资产 | 知识库、文档、分块、长期记忆 | 核心资料外流，且很难证明泄露范围 |
| 业务数据 | 会话、消息、附件、工具产物 | 客户名单、报价、合同原文 |
| 凭据 | `secrets`、渠道配置、模型 Key | 直接接管外部系统 |

现实中泄露不走"黑客攻破"，走这四条**正常功能**路径：

1. **模型外发**：上下文里带着机密文档发到未获批的供应商；
2. **工具与执行器**：产物下载、输入挂载、容器出网、MCP 转发；
3. **越权读取**：同租户的 developer 互看、运维直连数据库、备份文件流出；
4. **派生数据残留**：索引、语义缓存、会话版本、备份、日志、导出表格。

### 1.1 根因：控制很多，但缺少共同语言

平台已经有 RBAC、ABAC、工具策略、外发白名单、内容审核、沙箱、审计链、凭据加密。
问题是这些控制各自为政，**没有"这条数据有多敏感"这个共同维度**：

- 外发白名单只能按**目的地**放行或拒绝，`security.md` 已明确写出
  "当前白名单对发送到同一目的地的所有负载统一生效"——同一家模型供应商，
  发公开资料和发并购方案走的是同一条通道；
- ABAC 只能匹配 `owner_id` / `labels` 的等值比较，`labels` 是自由字符串，
  `{"team":"finance"}` 和 `{"dept":"财务"}` 无法互认，也没法参与外发决策；
- 内容审核按正则命中，不理解"这一段来自 L3 文档"，脱敏强度和是否放行只能一刀切；
- 审计能证明"谁调用了什么"，但不能回答客户最关心的那句：
  **"我的哪一级数据，在什么时候，被送到了哪里？"**

所以本需求的核心不是再加一层防护，而是**给数据打上级别，让已有的每一层控制都按级别决策**。

### 1.2 现状基线

| 能力域 | 现状 | 缺口 | 本需求 |
|---|---|---|---|
| 租户隔离 | ORM 层强制 `tenant_id`，跨租户 404 | 无 | 复用 |
| 角色授权 | 三角色 RBAC，服务端校验 | 粒度是动作，不是数据 | 复用 |
| 资源授权 | ABAC 等值匹配 `owner_id` / `labels` | 无级别维度 | FR-3 |
| 凭据 | AES-256-GCM、AAD 绑租户、只写不读 | 无 KMS、无按级别限制使用 | FR-10 |
| 外发 | `DATA_EGRESS_ENABLED` + 目的地白名单 | 不区分数据类别 | FR-4 |
| 内容检查 | input/output 两侧正则，`block/redact/log` | 不覆盖工具结果、知识库、附件 | FR-5 |
| 执行隔离 | Docker/gVisor/Firecracker，默认断网，输入只读挂载 | 产物无级别，挂载不看级别 | FR-2、FR-6 |
| 审计 | 哈希链 + 外部锚定，只记元数据 | 无保密事件类型、无按级别检索 | FR-8 |
| 留存 | 会话版本 20 版、备份 7 份 | 无按类别策略、无级联 | FR-7 |
| 打标 | 无 | 全部 | FR-1 |

## 2. 目标与非目标

### 2.1 目标

1. **可分级**：企业能用一套统一级别（L1–L4）标记平台内的主要数据对象，且标记能自动继承到派生数据。
2. **可管控**：级别能参与授权、外发、内容检查、导出、留存五类决策，且**默认拒绝**。
3. **可追溯**：任一运行可回溯"用了哪些级别的数据、发往哪里、结果如何"，审计不含正文。
4. **可证明**：能对客户/审计方出示一份按级别的数据流向报告，而不是口头承诺。
5. **不牺牲可用性**：默认配置下（未分级）行为与现在完全一致，升级不产生批量 403。

### 2.2 度量（验收口径）

| 指标 | 目标 |
|---|---|
| L3/L4 数据发往未获批目的地的比例 | 0，且拦截发生在请求发出**之前** |
| 分级缺失时的行为 | 按租户默认级别处理（可配 L1 或 L3），**不允许"无级别即放行"** |
| 分级判定引入的额外模型调用 | 0（纯规则/继承，不引入分类器） |
| 未分级部署升级后的行为差异 | 0（灰度开关默认关） |
| 审计中出现的正文/凭据 | 0 |

### 2.3 非目标

- 不做终端 DLP（员工笔记本、U 盘、打印）——那是客户侧的 MDM/DLP 产品。
- 不做自动内容识别的准确率承诺（v1 只做规则、继承和人工打标）。
- 不做跨租户的统一视图；级别定义按租户可配，平台只提供默认模板。
- 不做对外水印取证（P2 再评估）。

## 3. 用户与场景

| 角色 | 关心什么 |
|---|---|
| 平台管理员 | 级别定义、默认级别、外发矩阵、谁能改级别 |
| 数据 owner（业务负责人） | 给自己的知识库/Agent 打标，批准共享 |
| Agent 开发者 | 知道哪些数据能进上下文、哪些工具会带出数据 |
| 安全/审计人员 | 按级别查流向、查拒绝、导出证据 |

**主场景**：财务同事把《Q4 预算》上传到知识库并标为 L3 → 绑定该知识库的 Agent 回答问题时，
检索片段进入上下文 → 运行要调用外部模型 → 外发策略检查"目的地上限级别 ≥ 片段级别"→
不满足则拒绝并写审计 → 用户看到稳定错误码与可操作提示（换本地模型/申请例外）。

## 4. 分级模型

### 4.1 四级定义

| 级别 | 名称 | 判定依据 | 默认控制 | 允许去向 |
|---|---|---|---|---|
| L1 | 公开 | 已对外发布 | 无额外限制 | 任意已配置目的地 |
| L2 | 内部 | 仅员工可见 | 登录 + 租户内授权 | 已获批的境内供应商 |
| L3 | 机密 | 泄露造成实质损失 | 按需授权 + 导出审批 + 落审计 | 仅白名单目的地，且需显式允许 L3 |
| L4 | 绝密 | 泄露可能致命或涉法 | 白名单 + 双人审批 + 禁止模型外发 | 仅本地/私有化模型，或完全禁止出平台 |

级别是**有序枚举**，比较用"最严格"原则：一次请求里只要有一个片段是 L4，整次外发按 L4 判定。

### 4.2 资源映射

| 资源 | 表 | 新增字段 | 说明 |
|---|---|---|---|
| 知识库 | `knowledge_bases` | `sensitivity` | 库级默认，文档可覆盖 |
| 知识文档 | `knowledge_documents` | `sensitivity`、`sensitivity_source` | `manual` / `inherited` / `policy` |
| 知识分块 | `knowledge_chunks` | 不落列，检索时继承文档 | 避免分块级别与文档漂移 |
| 长期记忆 | `memories` | `sensitivity` | 由来源会话推导或人工设置 |
| 会话 | `conversations` | `sensitivity` | 取历史消息最高级别，只升不降 |
| 消息附件 | `message_attachments` | `sensitivity` | 上传时判定 |
| 工具产物 | `tool_artifacts` | `sensitivity` | 继承调用的输入级别与工具策略上限 |
| Agent | `agents` | `sensitivity_cap` | 该 Agent 允许处理的上限，超限直接拒绝运行 |
| 技能/记忆导入包 | `skills`、`memories` | `sensitivity` | 导入即按包内最高级别 |

> 选择"新增列"而不是复用 `labels`：`labels` 是自由键值，不保证有序、不可比较，
> 也不该让"级别"这种必须强制执行的属性退化成可选标签。

### 4.3 继承规则（单向、只升不降）

```text
知识库 L3 ──继承──> 文档（未手动标）L3 ──检索──> 分块 L3 ──注入──> 会话 L3 ──> 运行 L3
产物继承调用的输入级别与工具声明的 max_sensitivity 中较严者
派生数据（索引、缓存、导出）一律继承源级别
```

- 下调级别**与修改资源同权限**（`write:agents` 等），但必须写 `sensitivity.downgrade` 审计（含可选原因字段）；更严的"降级需 `write:policy`"作为后续选项，尚未启用；
- 上调级别任何有写权限的人都能做；
- 删除源对象不改变派生数据级别，只触发级联清理（FR-7）。

## 5. 功能需求

### FR-1 分级打标（P0）

**描述**：资源创建/更新时可设置 `sensitivity`，未设置时取租户默认级别。

**规则**：
- 租户级配置：`DEFAULT_SENSITIVITY`（默认 `L1`），以及 `ENFORCE_SENSITIVITY`（默认 `false`，
  关闭时全链路按 L1 处理，保证存量部署零差异）；
- 打标入口：API 字段 + 界面下拉；上传文档时支持按文件名规则**预填**（如 `*合同*` → L3），
  预填只是建议值，可人工覆盖；
- 级别的定义（名称、颜色、是否允许外发）存在租户配置里，四级是**默认模板**不是硬编码；
- 每次打标/改标写审计 `sensitivity.set`（资源类型、资源 id、旧级别、新级别、原因）。

**验收**：
- 新建知识库不传 `sensitivity` 时落库为租户默认值；
- `ENFORCE_SENSITIVITY=false` 时，即使标了 L4，行为与当前版本完全一致；
- 改级别产生审计，且审计 detail 不含文档正文；
- 非法级别值返回 422，不做静默降级。

### FR-2 分级继承（P0）

**描述**：派生数据自动继承源级别，不依赖调用方显式传参。

**规则**：
- 文档上传/更新时按"手动值 > 知识库值 > 租户默认"解析，写入 `sensitivity_source`；
- 检索结果（`/knowledge-bases/{id}/search`、Agent 检索工具）返回的每个片段带 `sensitivity`；
- 会话级别 = `max(历史消息附件级别, 本轮检索片段级别, 本轮附件级别)`，只升不降；
- 工具产物：`max(输入挂载产物级别, 工具定义 max_sensitivity)`，写 `tool_artifacts.sensitivity`；
- 派生数据（知识分块、向量、语义缓存、导出文件、备份）继承源级别，缓存键包含级别，
  避免 L3 的答案被 L1 请求命中。

**验收**：
- L3 知识库下未手动标的文档，检索片段返回 L3；
- 同一问题先用 L3 会话问、再用 L1 会话问，语义缓存不串（`semantic_cache_entries` 带级别）；
- 产物级别取输入与工具上限的较严者，测试覆盖两种组合。

### FR-3 分级授权（P0）

**描述**：扩展现有 ABAC，让 `sensitivity` 成为**一等匹配属性**，而不是塞进 `labels`。

**规则**：
- `AbacRule.match` 新增 `sensitivity` 键，支持等值与 `$subject.max_sensitivity` 引用；
- 主体属性新增 `max_sensitivity`（成员级，默认 L4，可由管理员下调）；
- 超限读取返回 403，与既有 ABAC 拒绝保持一致（实现见 `abac.decide` 的分级下限判定）；
  列表接口先按级别过滤再分页，避免"第 2 页全是 L3"漏出去；
- 现有"有规则即默认拒绝"的语义不变；级别判定在资源规则之后、数据返回之前执行；
- Admin 绕过策略沿用 `ABAC_ADMIN_BYPASS`，但对 L4 的**下载与导出**不绕过（需显式双人审批）。

**验收**：
- `max_sensitivity=L2` 的成员读 L3 知识库返回 404，列表过滤后分页；
- 规则里写 `sensitivity: "L4"` 时，L3 资源不命中；
- 越权尝试写 `abac.deny` 审计，含规则名与资源 id，不含内容；
- 关闭 `ENFORCE_SENSITIVITY` 时该维度不参与判定。

### FR-4 外发分级管控（P0）

**描述**：把现有"目的地白名单"升级为"目的地 × 数据级别"矩阵。

**规则**：
- 配置兼容现有格式并向后兼容：
  ```json
  {
    "default": [
      {"target": "model:https://api.example.com/v1/chat/completions", "max_sensitivity": "L2"},
      {"target": "mcp:office:https://mcp.example.com/rpc", "max_sensitivity": "L3"}
    ]
  }
  ```
  字符串形式的旧配置等价于 `max_sensitivity: "L4"`（保持现有行为，不让升级变成全量拒绝）；
- 检查点在**请求序列化之后、发出之前**，对最终 payload 计算实际级别：
  上下文消息、检索片段、记忆、附件、工具结果各自的 `sensitivity` 取最大值；
- 覆盖范围沿用现有实现（OpenAI 兼容 / Anthropic / Ollama / HTTP MCP），
  新增：渠道（IM 网关）出站、Webhook 回调；
- 拒绝返回稳定错误码 `egress_denied`，提示里说明"级别 L3 超过目的地上限 L2"，
  **不返回 payload 内容**；
- 例外机制：带过期时间与审批人的 `egress_exception`，一次性生效，写审计。

**验收**：
- 用可观测的测试接收端验证：拒绝发生在请求发出前，接收端零请求；
- L3 请求命中 `max_sensitivity=L2` 的目的地 → `egress_denied` + 审计含租户/运行/目的地/级别；
- 放行的请求审计只记级别与目的地，不记 prompt；
- 旧版字符串白名单配置行为不变（回归测试）。

### FR-5 内容检查扩展到数据面（P1）

**描述**：现有 guardrail 只查 input/output 文本；机密泄露更常发生在工具结果与知识库正文。

**规则**：
- 新增检查点：工具结果回填上下文前、知识库片段注入前、附件解析后；
- 每个检查点可独立配置动作（`block/redact/log`）与适用级别；
- 与级别联动：L3 以上命中 PII/密钥规则时默认 `redact` 而非 `log`；
- 脱敏后的文本才进入上下文与落库，原始文本不留存（与现有 input redact 一致）；
- 检查器异常时按 `GUARDRAIL_FAIL_OPEN` 处理，但 L4 强制 fail-closed。

**验收**：
- 工具结果含身份证号 → 上下文里是 `[REDACTED]`，`tool_invocations` 里是原文（工具记录是证据，
  不是上下文），审计记录命中规则名；
- 知识库 L3 片段含密钥 → 注入前脱敏；
- 检查器抛异常时 L3 放行并记事件、L4 拒绝，两条测试都要有。

### FR-6 导出与下载管控（P1）

**描述**：当前产物的下载/预览只做对象授权，没有"级别 + 批量"概念。

**规则**：
- L3 及以上：单次下载写 `artifact.download` 审计（含级别、大小、SHA-256、主体）；
- L3 批量导出（> N 个文件或 > M 字节）需审批，复用 `ToolApproval` 流程；
- L4：默认禁止下载到本地，只允许在平台内预览；开启需租户级开关 + 双人审批；
- 产物下载保持 `application/octet-stream` + attachment（已有），并新增
  `X-Content-Sensitivity` 响应头供客户侧网关识别；
- 用量报表、审计导出等"聚合数据"按最高级别处理，导出文件本身带级别水印字段。

**验收**：
- L3 单次下载产生审计；L4 下载在默认配置下 403；
- 批量导出触发审批，未批准时不可下载；
- 响应头存在且值正确，未分级资源不带头（不制造噪声）。

### FR-7 留存与级联删除（P1）

**描述**：现有留存只有会话版本 20 版、备份 7 份两个数字，且删除不保证派生数据一起走。

**规则**：
- 租户级策略表 `retention_policies`：`data_class`（conversation/document/artifact/audit/memory）×
  `days`，到期由调度任务清理；
- 删除源对象时**同步**清理：知识分块与向量、语义缓存条目、预览缓存、导出临时文件；
  备份不在删除路径上，靠备份到期清理（已有 `backup_retention`）；
- 审计不参与自动清理（审计是证据），但提供"按级别归档"配置；
- 删除动作写 `data.delete` 审计，记对象类型/id/级别，不记内容。

**验收**：
- 删除 L3 文档后，检索不到、向量表无残留、缓存无命中；
- 过期清理按策略执行且有审计；恢复旧备份不会让已删对象重新可见（文档明确说明恢复边界）。

### FR-8 审计与证据（P0 事件，P1 报表）

**描述**：审计链已有，缺的是保密语义。

**规则**：
- 新增事件类型：`sensitivity.set`、`sensitivity.downgrade`、`egress.deny`、`egress.allow`、
  `artifact.download`、`data.delete`、`retention.purge`；
- 所有事件只记元数据（级别、目的地摘要、对象 id），延续"不记正文与凭据"的既有原则；
- 新增查询：按级别、按目的地、按时间窗聚合的"数据流向"接口；
- 出口是一份可下载的报告（CSV/XLSX），内容为聚合计数，不含明细正文。

**验收**：
- 每个新事件都能在 `/audit-logs` 查到且链校验通过；
- 数据流向报告能回答"过去 30 天 L3 数据去过哪些目的地、各自多少次、被拒几次"；
- 报告文件本身标注级别并可被下载审计覆盖。

### FR-9 管理界面（P1）

- 「组织与权限」下新增「数据分级」页：级别定义、默认级别、强制开关、外发矩阵编辑；
- 资源列表页展示级别徽标，支持按级别筛选；
- 知识库/文档详情可改级别（带原因输入）；
- 外发拒绝在运行详情里给出可操作提示，而不是只显示错误码。

### FR-10 密钥与备份（P2）

- `SECRETS_KEY` 支持 KMS/HSM 托管（信封加密），保留环境变量方式作为自托管默认；
- 备份导出默认**不含** L3/L4 正文，只含元数据；需要完整备份时显式开关 + 加密口令；
- 密钥轮换流程文档化，`key_version` 支持双版本并存解密（迁移期）。

## 6. 数据模型与接口

### 6.1 新增/变更字段

| 表 | 字段 | 类型 | 说明 |
|---|---|---|---|
| `tenants`（或 `runtime_settings`） | `sensitivity_enabled` | bool | 总开关，默认 false |
| 同上 | `default_sensitivity` | enum | 默认 L1 |
| 同上 | `sensitivity_levels` | json | 自定义级别名称与颜色 |
| `knowledge_bases` / `knowledge_documents` / `memories` / `conversations` / `tool_artifacts` / `message_attachments` | `sensitivity` | enum | 见 §4.2 |
| 同上 | `sensitivity_source` | enum | manual / inherited / policy |
| `agents` | `sensitivity_cap` | enum | 允许处理的上限 |
| `memberships` | `max_sensitivity` | enum | 成员可读上限 |
| `tool_definitions` | `max_sensitivity` | enum | 工具可处理/可外发的上限 |
| 新表 `retention_policies` | — | — | 见 FR-7 |
| 新表 `egress_exceptions` | — | — | 一次性例外，带过期与审批人 |

迁移：Alembic 单版本，`sensitivity` 默认 `L1`（非空），`ENFORCE_SENSITIVITY=false` 时不影响现有行为。

### 6.2 接口

| 方法 | 路径 | 说明 | 权限 |
|---|---|---|---|
| GET/PUT | `/api/v1/confidentiality/settings` | 开关、默认级别、级别定义 | `read` / `write:policy` |
| GET/PUT | `/api/v1/confidentiality/egress-matrix` | 目的地 × 上限级别 | `read` / `write:policy` |
| POST | `/api/v1/confidentiality/egress-exceptions` | 申请一次性例外 | `write` |
| GET | `/api/v1/confidentiality/flow-report` | 按级别/目的地的聚合流向 | `read`（admin） |
| PATCH | `/api/v1/{resource}/{id}` | 复用现有更新接口，新增 `sensitivity` 字段 | 沿用 |

> 不新增"读原文"类接口；级别变更不改变资源读取路径，只在既有路径上多一道判定。

## 7. 非功能需求

| 维度 | 要求 |
|---|---|
| 性能 | 分级判定为纯内存比较，单次请求额外开销 < 1ms；不引入模型分类器 |
| 失败模式 | 策略引擎异常时 **fail-closed**（L3/L4 拒绝），并写 `policy.error` 审计；L1/L2 按配置 |
| 兼容 | 开关默认关闭时，所有接口契约与行为不变；旧白名单配置可无损读取 |
| 多租户 | 级别定义、策略、例外全部租户隔离，跨租户 404 |
| 可观测 | 指标只加低基数维度（级别、动作、结果），不加资源 id |
| 迁移 | 提供 `scripts/` 下的存量打标脚本（按知识库名/文档名规则批量预标） |

## 8. 边界（明确不做）

- **不做自动语义分级**。v1 只有人工打标、规则预填、继承三种来源；接分类器意味着
  额外的服务依赖、超时降级和"判错了谁负责"的治理问题，先留边界。
- **不做 OCR/图片内容分级**。图片走视觉模型，文本规则覆盖不到。
- **不做终端与网络层 DLP**。平台只对"经过平台的"数据负责。
- **不做跨租户级别统一**。级别定义是租户资产；平台只给默认模板。
- **不做不可抵赖水印**。屏幕水印、文档指纹属于 P2 之后的取证能力，且需要客户端配合。
- **不承诺 100% 识别**。分级是"声明式"的，准确性取决于打标；文档必须写清这一点，
  避免把"平台能防住所有泄露"写进销售话术。
- **不改变既有权限模型**。级别是叠加维度，不替代 RBAC/ABAC；关掉开关即回到现状。

## 9. 分期与验收

### P0（V0.5）：能标、能拦、能查

FR-1 分级打标、FR-2 继承、FR-3 分级授权、FR-4 外发矩阵、FR-8 审计事件。

**端到端验收（一条主线，对齐 `security.md` 的"一份产物贯穿"思路）**：

1. 新建租户，开启 `ENFORCE_SENSITIVITY`，默认级别 L2；
2. 上传一份标为 L3 的文档到知识库，验证检索片段带 L3、会话升级为 L3；
3. 配置外发矩阵：模型 A 上限 L2、模型 B 上限 L3；
4. 用绑定模型 A 的 Agent 提问 → 请求被拒、接收端零请求、`egress.deny` 审计可查；
5. 切到模型 B → 放行，审计只有级别与目的地，无 prompt；
6. 下调文档级别与修改文档同权限，且写 `sensitivity.downgrade` 审计；
7. 关闭开关 → 上述场景全部回到当前版本行为。

### P1（V0.6）：能脱敏、能导出管控、能留存

FR-5 内容检查扩展、FR-6 导出下载、FR-7 留存级联、FR-9 界面、FR-8 报表。

### P2：能证明、能托管

FR-10 KMS/备份加密、水印取证、自动分级建议。

## 10. 风险与取舍

| 风险 | 影响 | 取舍 |
|---|---|---|
| 打标成本高，客户不愿做 | 功能空转 | 提供规则预填 + 批量脚本 + 默认级别兜底，先让"未标"也安全 |
| 默认 L3 太严导致体验差 | 大量 403 | 默认 L1 但允许租户改；文档给出"从严起步"的实施建议 |
| 级别只升不降导致误标难纠正 | 数据越来越"脏" | 提供降级通道（需权限 + 原因 + 审计），不做静默修正 |
| 外发检查增加延迟 | 流式首字变慢 | 检查在 payload 组装后一次完成，不逐 token 判定 |
| 与客户已有 DLP 重复 | 采购质疑 | 定位为"平台内数据流向控制"，通过 `X-Content-Sensitivity` 与客户网关对接 |
| 审计量增长 | 存储成本 | 只记元数据；提供按级别归档与保留期 |

## 11. 待确认

1. 级别枚举是固定四级还是租户可增删（影响 `sensitivity` 是 enum 还是 string + 序表）？
2. L4 是否允许"完全不出平台"的部署形态（即只允许本地模型），还是保留例外通道？
3. 外发矩阵的配置粒度是"目的地 URL"还是"供应商"（同一供应商多端点时前者更准、运维更烦）？
4. 存量数据默认级别取 L1 还是 L3（影响存量客户升级体验）？

## 12. P0 实现进展

已落地（默认关闭，开关与默认级别都是运行时配置白名单键，支持租户级覆盖与热生效）：

| 需求 | 落地位置 | 说明 |
|---|---|---|
| FR-1 分级打标 | `services/governance/sensitivity.py`；`knowledge_bases` / `knowledge_documents` / `conversations` / `memories` / `tool_artifacts` 的 `sensitivity` 列 | 非法级别 422，不静默降级；降级写 `sensitivity.downgrade` 审计 |
| FR-2 继承 | `knowledge_base/knowledge.py` 的 `add_document`、上传与目录同步、产物索引、`memory_store/memory.py` | 文档继承库级别并记 `sensitivity_source`；产物继承运行级别；记忆注入带级别 |
| FR-3 分级授权 | `abac.py` 的 `member_sensitivity_limit` / `decide` / `visible` | `memberships.max_sensitivity` 限制成员可读上限，列表先按级别过滤再走规则 |
| FR-4 外发矩阵 | `data_egress.py` | 目的地条目支持 `{target, max_sensitivity}`；旧字符串条目等价不限级别；拒绝写 `egress.deny` |
| FR-6 下载管控（部分） | `sensitivity.guard_download`；`artifacts.py` 下载、`documents.py` 原件下载 | L4 默认禁止下载（`SENSITIVITY_L4_DOWNLOAD` 可开）、L3+ 写 `artifact.download` 审计、响应头带 `X-Content-Sensitivity`；平台内预览不受限 |
| FR-8 审计 | 事件 `sensitivity.set` / `sensitivity.downgrade` / `egress.deny` / `egress.allow` / `artifact.download` | 只记元数据，不记正文与负载 |
| FR-8 流向报表 | `GET /api/v1/confidentiality/flow-report`（admin）+ 配置页「数据流向」卡片 | 按级别/动作/**目的地**聚合最近 N 天，只含计数；目的地按当前白名单把 `destination_hash` 映射回目标，映射不到显示「已移除」 |
| 配置接口 | `api/v1/governance/confidentiality.py` | `GET/PUT /api/v1/confidentiality/settings`；写入依赖 `RUNTIME_SETTINGS_ENABLED` |
| 配置界面 | `features/confidentiality/ConfidentialityPanel.tsx`（侧栏「组织与权限 → 数据分级」） | 开关、默认级别、L4 下载开关、级别定义、外发矩阵（只读）；显示每个键的生效来源 |
| 批量打标脚本 | `backend/scripts/tag_sensitivity.py`（`python -m scripts.tag_sensitivity --tenant default --rule "合同*=L3" [--dry-run]`） | 只升不降（降级需 `--allow-downgrade`）、默认跳过系统库、走 `sensitivity.record_change` 留审计 |
| 打标界面 | `KnowledgePanel` 的库级选择器 + 文档「编辑元数据」里的级别；`AgentEditor` 的「数据级别上限」；`ArtifactPanel` 的级别列与筛选 | 见下方批量脚本 |
| FR-5 数据面内容检查 | `guardrails.check_surface`；挂载点：`chat_attachments`（附件）、`conversation_knowledge`（知识片段）、`agent_harness.build_tool_message`（工具结果） | 复用同一套策略表，新增三个 direction；**L3 起 log 自动升级 redact**，**L4 引擎错误强制 fail-closed**；事件仍只存哈希与长度 |
| FR-7 留存与级联删除（核心） | `services/governance/retention.py`、`api/v1/governance/retention.py`、`retention_policies` 表、配置页「数据留存」卡片 | 三类：会话/产物/文档；默认全关；批量上限；删除写 `data.delete` 审计；产物连带删文件与索引文档；**长期记忆不在本表管辖**（已改为可插拔记忆后端） |
| 测试 | `test_sensitivity.py`（30 条）+ `test_retention.py`（13 条）+ `test_guardrails_data_plane.py`（7 条）+ `ConfidentialityPanel.test.tsx`（3 条） | 含旧格式白名单兼容、跨租户不回落、记忆级别传递、L4 下载闸门、文档级改标审计 |

**与本文档的偏差（有意为之，需在下一轮确认）**：

1. 级别取**固定四级枚举**（§11 第 1 问的默认答案），因为比较与跨资源排序需要稳定序；
2. 外发矩阵按**目的地 URL**（§11 第 3 问的默认答案），与既有白名单键完全一致；
3. `sensitivity` 不写入 `labels`，而是独立列（理由见 §4.2 注释）；
4. 记忆级别已并入运行级别（`retrieve_block` 返回 `MemoryBlock{text, sensitivity}`），
   提炼记忆继承会话级别，导入按「档案级别与租户默认取严」；
5. 前端已有配置页与知识库库级打标；**Agent 能力上限、文档级打标、按级别筛选**仍走 API。

**已知代价**：ABAC 列表过滤在分级开启后需要额外一次成员记录查询；
若某个租户的知识库/Agent 数量级很大，再考虑把 `max_sensitivity` 放进 Principal 缓存。

## 13. 下一步（P1）

按价值排序：

1. ~~**导出与下载管控**（FR-6）~~：已完成「L4 默认禁下载 + L3 起审计 + 响应头标识」；
   剩下「批量导出走审批」——目前没有批量导出端点，接入时复用 `ToolApproval`；
2. ~~**留存与级联删除**（FR-7）~~：已实现会话/产物/文档三类；记忆类别等记忆后端稳定后再接；
3. ~~**内容检查扩展到工具结果与知识库片段**（FR-5）~~：已覆盖附件/知识片段/工具结果；图片 OCR 审核仍不做；
4. ~~**数据流向报表**（FR-8 的聚合视图）~~：已实现按级别/动作/**目的地**聚合；
5. ~~前端补齐与批量打标~~：Agent 能力上限、产物级别筛选、文档级打标、L4 下载被拒提示、批量打标脚本均已完成。

## 14. 启用清单（运维）

全部默认关闭，按需逐项打开；任一项关闭时行为与引入分级之前一致。

| 变量 | 默认 | 作用 |
|---|---|---|
| `SENSITIVITY_ENABLED` | `false` | 分级总开关。打开后级别参与授权、外发、脱敏、下载、留存判定 |
| `DEFAULT_SENSITIVITY` | `L1` | 未标级别资源的默认级别（`L1`–`L4`） |
| `SENSITIVITY_L4_DOWNLOAD` | `false` | 是否允许把 L4 产物下载到本地（预览不受影响） |
| `DATA_EGRESS_ENABLED` | `false` | 外发开关。打开后未在白名单里的目的地一律拒绝 |
| `DATA_EGRESS_ALLOWLIST` | `{}` | 形如 `{"<tenant-id>": ["model:https://…/v1/chat/completions", {"target": "mcp:office:https://…/rpc", "max_sensitivity": "L3"}]}`；字符串条目等价于不限级别 |
| `RETENTION_SWEEP_ENABLED` | `false` | 留存清理后台循环；策略在「数据分级 → 数据留存」里配 |
| `RETENTION_SWEEP_TICK_SECONDS` | `3600` | 扫描间隔 |
| `RETENTION_BATCH_LIMIT` | `500` | 单次每个类别最多删多少条 |
| `GUARDRAIL_ENABLED` | `false` | 内容审核总开关（数据面三个方向也受它控制） |
| `GUARDRAIL_FAIL_OPEN` | `true` | 规则引擎异常时是否放行；**L4 数据不受此项影响，始终 fail-closed** |
| `RUNTIME_SETTINGS_ENABLED` | `false` | 允许在界面上改 `SENSITIVITY_ENABLED` / `DEFAULT_SENSITIVITY` / `SENSITIVITY_L4_DOWNLOAD`（租户级、热生效） |

> 环境变量优先于界面配置：运维显式写进 `.env` 的键会盖住租户级覆盖，
> 「数据分级」页会显示每个键的生效来源，改了不生效时先看那一列。

## 15. P2 实现进展（本地可验证部分）

### 15.1 KMS/HSM 信封加密

- `services/governance/keyring.py`：`KeyProvider` 协议 + `LocalKeyProvider`。
  DEK 每次写入随机生成；KEK 只包 DEK，格式 `env:<版本>:<wrapped>:<nonce>:<cipher>`。
- `SECRETS_KMS_KEYS` 是 `{"版本":"base64 32 字节"}`，`SECRETS_KMS_ACTIVE_VERSION`
  选活跃版本；轮换时保留旧版本即可双读，密文头里的版本决定用哪把 KEK。
- 旧版 `SECRETS_KEY` 的 `nonce.cipher` 继续解密；关闭 `SECRETS_KMS_ENABLED`
  时写入格式与旧版逐字节一致。
- 接云 KMS/HSM 只需实现 `KeyProvider.wrap/unwrap`，`secrets.py` 与渠道配置不用改。

### 15.2 备份加密

- `BACKUP_ENCRYPTION_KEY`（base64 32 字节）打开后，落盘备份写成
  `PRISM-BACKUP-1\n + base64(nonce).base64(cipher)`，AAD 绑定 magic。
- `read_backup` 自动识别明文/密文；密文但未配置口令时明确 503，不当作 JSON 硬解析。
- 旧备份保持明文可读，不需要批量迁移。

### 15.3 下载水印（元数据 + 可见层）

- 产物下载与知识库原件下载响应新增 `X-Content-Watermark`：
  `prism-wm.v1.<base64url(payload)>.<hmac>`，payload 含租户、操作人、资源、级别、时间。
- 用 `SECRETS_KEY` 的 HMAC 签名；没配密钥仍生成标记但 `verify_token` 返回 None。
- 前端 `VisibleWatermark` 在知识库原件图片预览、产物 Markdown 预览上叠一层
  斜向可见水印（当前用户 / 时间 / 级别 / 资源）；PDF 在外部打开时不叠加。
- **文件级不可见水印**（`SENSITIVITY_ENABLED=true` 时默认尝试）：
  - `.txt/.md/.log`：末尾追加零宽字符编码的 token；
  - `.docx/.xlsx/.pptx`：ZIP 内写入 `prism-fingerprint.json`；
  - `.png`：RGB 最低位 LSB 隐写；
  - `.pdf`：写入 `/Keywords` 元数据；
  - 单文件上限 `WATERMARK_EMBED_MAX_BYTES`，失败/超限回退原文件；
  - 成功时响应额外带 `X-Watermark-Embedded: 1`，内容长度会变。
- **仍不是取证级**：LSB/零宽水印在截图、转码、打印后会丢失；没有不可抵赖签名。

### 15.4 分级建议（规则 / LLM）

- `sensitivity.suggest(name, text)`：L4/L3/L2 关键词规则，取最严格一级，返回
  `{level, reasons, matched}`；只建议、不自动落库。
- `SENSITIVITY_CLASSIFIER=llm` 时走 `classifier.py`：用现有 AI 网关让模型只输出
  `{"level":"L1..L4","reason":"..."}`；模型不可用或输出无法解析时**回退规则**，
  不阻断上传。
- 内部接口 `POST /api/v1/confidentiality/suggest`（`include_in_schema=False`，
  READ 权限）；CLI：`python -m scripts.suggest_sensitivity --name ...`。
- 数据分级页支持管理员手动试跑脱敏样本，显示建议级别和理由。启用 LLM 时样本会发送给配置的模型服务。上传时自动建议和专用 ML 分类模型仍未接入。

### 15.5 启用

| 变量 | 默认 | 说明 |
|---|---|---|
| `SECRETS_KMS_ENABLED` | `false` | 打开后新密文走信封加密 |
| `SECRETS_KMS_KEYS` | `{}` | 多版本 KEK，轮换期保留旧版本 |
| `SECRETS_KMS_ACTIVE_VERSION` | `1` | 当前写新密文用哪把 KEK |
| `BACKUP_ENCRYPTION_KEY` | 空 | 备份落盘加密口令；空 = 明文 |
| `SENSITIVITY_CLASSIFIER` | `rules` | `rules` / `llm`；llm 失败回退规则 |
| `SENSITIVITY_CLASSIFIER_MODEL` | 空 | llm 分类器模型；空 = `MODEL_NAME` |
| `WATERMARK_EMBED_ENABLED` | `true` | 分级开启时，下载把指纹写进文本/OOXML/PNG/PDF |
| `WATERMARK_EMBED_MAX_BYTES` | `20971520` | 超过这个大小只加响应头，不重写文件 |

测试：`tests/governance/test_confidentiality_p2.py`（KMS 轮换/双读、AAD 绑定、
备份加密、水印令牌、分级建议）+ `tests/execution/test_executor.py` 的下载头断言。

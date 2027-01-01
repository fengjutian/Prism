# 安全基线

<!-- acceptance: cross-tenant-admin-view status: implemented -->
验收状态：**跨租户管理员视图已落地**（[验收证据](acceptance/evidence/cross-tenant-admin-view.md)）

## 数据安全改造方案

本节描述待实施的控制与验收标准。现有的 RBAC、ORM 租户过滤、ABAC、工具策略、
凭据加密和审计锚定是改造基础。上线前应按实际部署验证策略覆盖和恢复能力。

> 数据分级、外发矩阵、内容检查扩展、导出管控与留存删除的完整需求与验收口径，见
> [features/governance/information-confidentiality.md](features/governance/information-confidentiality.md)
> （P0 已落地、默认关闭；P1/P2 仍为需求）。本节保持为"基线 + 差距"，不重复需求细节。

| 数据 | 主要流向 | 需要控制的边界 |
| --- | --- | --- |
| 会话、运行事件与工具结果 | API、运行记录、模型上下文 | 租户与资源权限、外发、留存 |
| 文件产物与附件 | 下载、预览、搜索、执行器、模型与工具 | 对象授权、输入挂载、外发、删除 |
| 知识与记忆 | 文档、分块、索引、检索与模型上下文 | 授权随派生数据传递、外发、级联清理 |
| 凭据与审计事件 | Secret 存储、工具执行、审计归档 | 密钥隔离与轮换、审计脱敏、恢复 |

### P0：统一资源授权

工具调用记录继承源 Agent 的读取规则。租户配置 Agent 读取规则后，调用列表会先过滤
不可见的调用，再计算分页和总数。带会话 ID 的调用还要求该会话属于记录中的 Agent。
通过调用 ID 查询产物列表时，不可见的调用返回 404，产物本身继续执行产物读取规则。

会话支持按 ID 配置 `conversation/read` 规则。已接入会话列表、详情、消息读写、
工作区中的会话与消息搜索、HTTP 运行记录与事件回放，以及关联会话的工具调用。
会话分叉、版本历史、WebSocket 握手与运行回放也校验来源会话。独立产物列表、
详情、下载、预览、搜索和挂载继承调用或运行记录关联的会话权限。启用会话规则后，
无可追溯来源的旧产物对受规则约束的用户隐藏。

- 在租户过滤和 RBAC 之后执行资源级授权。明确私有、显式共享和租户共享的业务语义，
  复用 ABAC 表达所有者和资源规则，并明确管理员绕过策略及其审计要求。
- 先覆盖[产物接口](../backend/app/api/v1/tools/artifacts.py)的列表、搜索、预览、
  下载，以及工具侧的 `artifact.read` 和执行器文件输入。搜索和列表应先过滤可见资源，
  再计算分页和总数。随后扩展到会话、运行、知识库和记忆。
- 验收使用两个租户和同一租户内多个身份，验证跨租户访问被阻止、未授权成员无法读取
  私有资源、已授权成员可正常访问，以及撤销共享后各入口均停止返回该资源。

### P0：控制模型与工具外发

当前部署可用 `DATA_EGRESS_ENABLED=true` 开启租户级目的地白名单。通过
`DATA_EGRESS_ALLOWLIST` 设置 JSON 对象，例如
`{"default":["model:https://api.example.com/v1/chat/completions","mcp:office:https://mcp.example.com/rpc"]}`。
模型条目匹配完整请求 URL，HTTP MCP 条目匹配服务器名与 URL，stdio MCP 条目匹配服务器名。
开启后，未列出的租户或目的地会在请求发出前被拒绝。结构化日志记录策略结果与目的地摘要。
这层检查覆盖 OpenAI 兼容、Anthropic、Ollama 的模型请求与工具网关 MCP 调用。
内容分级与按类别授权仍待实现，当前白名单对发送到同一目的地的所有负载统一生效。

- 在实际发送请求前由服务端执行外发策略。第一批覆盖[模型网关](../backend/app/services/model_providers/)
  和外部 MCP，按租户管理批准的供应商、端点和允许发送的数据类别。检查最终请求中的会话、
  检索片段、记忆、附件和工具结果。敏感数据只允许发送到批准接收该类别的目的地。
- 保留现有 Secret 绑定和执行前注入机制。审计记录租户、主体、运行、目的地、数据类别和
  策略结果，避免写入正文和凭据。生产部署应显式配置引导管理员密钥，避免生成的凭据出现在启动日志。
- 验收使用合成敏感数据和可观测的测试接收端。确认拒绝发生在请求发出前，
  放行请求只携带策略允许的数据，审计可按运行追溯且没有正文或凭据。

### P1：补齐数据留存与恢复

- 按数据类别指定负责人和保留期限。删除原始资源时同步处理搜索索引、文档分块、
  预览和缓存等派生数据。单独定义备份到期清理机制，避免恢复旧备份后重新暴露已删除数据。
- 默认 [Compose](../docker-compose.yml) 使用持久卷上的 SQLite；生产可切 PostgreSQL 或 MySQL
  （`DATABASE_URL`，同一套 Alembic 迁移）。部署时应保护数据库、
  产物目录和备份的存储权限与落盘加密，协调数据库与文件备份的恢复点，并独立托管
  `SECRETS_KEY`。制定凭据加密密钥的轮换和恢复流程。
- 在隔离环境定期恢复数据库、产物及匹配的密钥版本，验证产物可读、凭据可用、
  授权规则生效，并记录实际恢复时间和数据丢失范围。

第一批交付以一份产物贯穿验收。上传后验证各读取入口执行一致的授权，
再验证该产物进入模型请求或外部 MCP 前受到目的地策略约束。

## V0.1
- 模型 API Key 只从后端环境变量读取。
- CORS 限制来源。
- 不开放任意 Shell/Python/Node 执行接口；V0.3 起只通过受治理的 `executor` 工具、
  在 Docker 容器内执行，且默认关闭。
- 不把模型输出视为可信指令。
- 不在日志中打印密钥。

## Tool Security
每次工具调用校验调用身份、工具注册、JSON Schema、服务端 Policy、超时和配额，并记录审计事件。敏感操作引入人工审批。模型只能提出调用请求，不能授予自己权限。

### V0.2 已实现
- **deny-by-default**：没有 allow 规则命中就拒绝，规则由服务端维护，模型无法写入。
- 固定顺序：注册表 → JSON Schema → Policy → 审计 → 执行；前一步不过不进入下一步。
- 只向模型暴露**已被放行**的工具（未放行的连 schema 都看不到）。
- 注册工具不产生执行能力：`builtin` 只在白名单内执行，`mcp` 只能引用运维声明的服务器，
  `executor` 必须经过 Docker 且默认关闭。
- 每次调用写 `ToolInvocation`，并至少写一条 `AuditLog`；审计只记参数键名，不记参数值。
- 工具超时通过 `timeout_seconds` 控制；实现内部异常不向调用方泄露细节。

### MCP（V0.2）
- MCP 服务器的**启动命令只能由运维通过环境变量声明**，API 无法写入 `command`。
  数据库里只保存服务器名，避免「注册工具」变成任意代码执行。
- MCP 工具与内建工具走同一条治理链：注册表 → JSON Schema → Policy → 审计 → 执行，
  默认拒绝同样适用。
- 每次调用起独立子进程、用完即关；stderr 丢弃以防管道写满死锁；被取消时也会收进程。
  （现已改为按服务器复用连接池：同一服务器串行化、空闲回收、协议错误即丢弃重建。）
- 已知风险：MCP 服务器本身是外部进程，其行为不受本平台约束；只能对它做调用层治理。

### Skill（V0.2）
- 技能内容会被拼进 system prompt，属于**高信任输入**：只有 admin（`write:skills`）能写入。
- 技能内容计入 `SKILL_MAX_CHARS`，避免个别技能挤占上下文预算。
- 停用/缺失的技能在运行时跳过，不会静默改变已有 Agent 的行为而不留痕迹——
  生效列表记录在 `run.started` 事件中。

### 隔离执行器（V0.3）

- 命令只能来自调用参数，并完整经过 JSON Schema → Policy → 审计；注册工具时
  `config` 里不允许写死 `command` / `argv`，避免「注册即获得命令通道」。
- 镜像与运行时由工具定义约束；镜像名做白名单字符校验且不能以 `-` 开头，
  防止被 Docker 当成命令行选项（例如 `--privileged`）。
- 固定隔离参数：`--network none`、`--read-only` + `--tmpfs /tmp`、
  `--cap-drop ALL`、`--security-opt no-new-privileges`、`--pids-limit`、
  `--memory`/`--memory-swap`、`--cpus`；只挂载本次 workspace，不挂 docker socket。
- 默认非 root：Python 侧把后端进程的 `uid:gid` 传给容器，workspace 的 0700 权限
  不需要放宽；Windows 上 Docker Desktop 的 uid 映射不可靠，默认 `0:0`，强度弱于
  Linux 非 root，应显式设置 `EXECUTOR_USER`。直接调用 Rust 时默认 `65534:65534`
  （Windows `0:0`）。
- 超时先 `docker kill` 再 `rm -f`，避免容器残留；stdout/stderr 按字节截断。
- 产物只从 `/workspace/output` 收集普通文件，不跟随符号链接，拒绝 `../`、绝对路径
  和盘符；落盘时再次做包含性校验，SHA-256 在 Python 侧重算。
- 产物下载固定 `application/octet-stream` + attachment，避免用户内容在 API origin
  下被当 HTML 渲染。

**边界**：Docker 容器共享宿主机内核，隔离强度取决于 Docker 与内核配置，不是
microVM 级别的强隔离。需要独立内核时改用 `firecracker` 后端（见
[features/execution/executor-firecracker.md](features/execution/executor-firecracker.md)）。执行器进程被攻破时，
攻击面是运行它的宿主机账号与 Docker 权限，因此不要让它与不可信负载共享宿主机。

### 输入文件挂载（V0.3）

- **来源只能是本租户登记过的产物**（`ToolArtifact`）：挂载任意宿主机路径等于把
  宿主机的文件系统交出去，所以这里只认数据库里的产物记录。
- **跨租户挂不上**：产物读取走 ORM 强制租户过滤（`db/tenancy.py`），
  别人的 id 在当前会话里查不到；找不到与「属于别的租户」措辞完全一致，
  不泄露该 id 是否存在。
- **一律只读**（`:ro`）：容器里跑的是模型给的命令，可写就等于可改宿主机源文件。
- **目标路径两侧各校验一次**：Python 侧（`services/artifacts/service.py` `safe_input_target`）
  与 Rust 侧（`rust-executor/src/protocol.rs` `check_input_target`）规则一致——
  拒绝绝对路径、`..`、盘符与空片段；一边被绕过时另一边仍拦得住。
- **拒绝目录与符号链接**：Rust 侧用 `symlink_metadata` 要求来源是普通文件。
- **不挂到 `output/`**：产物就是从 `<workspace>/output` 收集的，
  挂过去会遮住产物收集目录。
- **不改变治理链**：输入挂载发生在参数校验与策略放行之后，被拒的调用走不到这一步。
- 部署注意：`ExecutionRequest` 带 `deny_unknown_fields`，**后端与 Rust 二进制必须同步升级**，
  否则新后端发的 `inputs` 字段会被旧二进制拒绝（表现为 `executor_error`）。

### 大 payload 旁路（V0.3）

- 旁路只影响"给模型看什么"，**不影响治理结论**：被拒绝、失败、越权的调用一律不剥离，
  这些信息本来就该完整回到模型。
- `artifact.read` 走完整治理链（Schema → Policy → 审计 → 执行），不是后门。
- **跨租户读不到**：取回靠 `invocation_id`，而 `tool_invocations` 属于 `TenantScoped`，
  由 ORM 事件强制过滤；别人的 id 查不到（表现为 `tool_not_found`，不泄露"是否存在"）。
- 审计只记参数**键名**（`argument_keys`），不记 `invocation_id` 的值，也不记结果内容。
- 平台内建工具按租户懒注册；管理员可以停用它（已存在就不再重建），
  也可以用 deny 规则显式禁掉（默认放行只发生在"没有任何规则命中"时）。

### 尚未实现
（原先列的三项已落地：工具调用配额见 [features/governance/tool-call-quota.md](features/governance/tool-call-quota.md)，
审计外部锚定见 [features/governance/audit-anchoring.md](features/governance/audit-anchoring.md)；
执行器网络策略见 [features/execution/executor-network.md](features/execution/executor-network.md)。）

### 限流与配额（已实现）
- 每密钥每分钟请求数（`RATE_LIMIT_PER_MINUTE`）与每 24 小时运行数（`DAILY_RUN_QUOTA`）。
- 超限返回 429 并带 `Retry-After`；失败运行同样计数，避免靠制造失败绕过。
- 后端可切换：`memory`（进程内）或 `redis`（ZSET 滑动窗口，多副本共享）。
- PostgreSQL、MySQL 与 SQLite 共用同一套 Alembic 迁移；`render_as_batch` 仅对 SQLite 开启。
  MySQL 连接使用 `READ COMMITTED` 并按 `wait_timeout` 回收连接。

## 认证与授权（V0.2）

### 已实现
- **认证默认开启**：除 `/health`、`/docs`、`/openapi.json` 外，全部接口要求 API Key
  （`Authorization: Bearer <key>` 或 `X-API-Key`）。
- 密钥只存 SHA-256 摘要；明文仅在创建响应中出现一次。
- 三角色 RBAC：`viewer`（只读）/ `developer`（写业务数据 + 调用已放行工具）/ `admin`（全部）。
  权限矩阵写死在代码中，不提供「改权限」接口。
- 权限在**服务端**校验，前端隐藏按钮不构成任何保护。
- 不允许停用最后一个可用的 admin 密钥，避免自锁。
- 审计记录操作主体（`key:<id>`），可追溯到具体密钥。
- `AUTH_ENABLED=false` 是本地开发的逃生口，等价于匿名管理员，生产必须保持默认值。

### Secret 存储（V0.4）

- 凭据用 **AES-256-GCM** 加密后入库，密钥来自环境变量 `SECRETS_KEY`（base64 的 32 字节），
  **不在数据库中**；AAD 绑定「租户 + 名称」，跨租户搬运密文会解密失败。
- 未配置密钥时写入返回 503，**不降级成明文**。
- 读接口只返回名称与版本，没有「取回明文」的端点。
- 工具参数里的 `{{secret:NAME}}` 在执行前一刻替换；落库的 invocation / 审批 / 审计
  都是模板，明文不落库。`secret.use` 审计只记名称。
- 未绑定或已不存在的 secret 统一返回 `secret_forbidden`，不区分原因（避免探测）。

### 资源级授权（ABAC，V0.4 已实现）

- RBAC 之后**再**过一层资源规则：按 `(resource_type, action)` 显式开启，
  有规则即默认拒绝，`deny` 优先于 `allow`。
- 资源属性只有 `owner_id` 与 `labels`，规则匹配是**等值比较**，不接受表达式，
  避免规则本身变成执行面。
- 拒绝会写 `abac.deny` 审计（规则名、动作、资源 id），但不记录资源内容。
- `ABAC_ADMIN_BYPASS=true`（默认）让 admin 不受资源规则约束，避免自锁；
  设为 false 后只有平台超管能兜底。细节见 [features/governance/abac.md](features/governance/abac.md)。

### 审计外部锚定（V0.4 已实现）

- 定期把链头 `(seq, entry_hash)` 写入 `audit_anchors`，并可选追加到
  文件 / HTTP 透明日志；锚点表自身也是 `prev_anchor_hash` 链。
- 校验时额外检查「当前最大 seq 是否小于已锚定 seq」，从而发现**尾部删除**。
- 边界：本地文件仍可能被删；要真正不可变，把 `AUDIT_ANCHOR_PATH` 指到
  WORM/append-only 介质，或用 `http` 后端。见 [features/governance/audit-anchoring.md](features/governance/audit-anchoring.md)。

### 多租户隔离（V0.2 已实现）
- 所有业务表带 `tenant_id`；租户来自 API Key 的归属或 OIDC 的 tenant claim。
- 隔离在数据访问层统一施加（SQLAlchemy `with_loader_criteria`），覆盖 `select`、
  `Session.get`、`count` 与显式 where，因此不会因为「某个查询忘了加条件」而泄露。
- 跨租户访问统一返回 404，不泄露资源是否存在。
- 唯一需要跨租户读的地方（按密钥哈希认证）必须显式
  `execution_options(include_all_tenants=True)`，绕过行为在代码中可见。
- 测试同时覆盖 ORM 层与 API 层，并有一条结构性测试要求所有模型都有 `tenant_id`
  （平台级全局表在 `app/models/platform_global.py` 显式登记后豁免，登记项失效会立刻报错）。

### 可观测性数据（V0.2）
- span 属性只放标识与计数（租户、agent、run、状态、字符数），
  **不放 prompt、消息内容或任何密钥**——链路后端通常比业务库更容易被更多人看到。
- 指标保持低基数：不把工具名、用户 id 之类会持续增长的维度放进指标属性。
- 日志已包含 `trace_id`/`span_id`，与链路互跳；日志脱敏原则同样适用。

### 组织与成员（V0.2 已实现）
- 租户有 `status`；停用后该租户的所有请求立即 403，恢复后即刻可用。
- 成员的 role **覆盖** IdP 声称的角色：平台可以按租户降权或提权，
  不必改 IdP 配置。`OIDC_REQUIRE_MEMBERSHIP=true` 可强制"必须先邀请"。
- 为不存在的租户签发密钥会被拒绝（404），避免出现"孤立密钥"。
- 已知取舍：**任何 admin 都可以开通新租户**，没有平台级超管角色。
  自托管可接受；多组织托管场景需要额外的平台管理员概念。

### 审计防篡改（V0.2 已实现）
- 审计日志只追加：没有更新/删除接口，ORM 层对 UPDATE/DELETE 直接抛错。
- 每条记录带 `(seq, prev_hash, entry_hash)`，按租户构成哈希链；
  `GET /audit-logs/verify` 能指出首个断裂点（改内容 / 删中间 / 插伪造都会暴露）。
- **边界**：没有外部锚定时，删除尾部记录检测不到（剩余链仍自洽）；拥有数据库
  完整写权限的人也可以重算整条链。现在已提供**外部锚定**（`audit_anchors` +
  file/http 后端），删除已锚定的记录或回退链头会被 `anchors_valid=false` 检出；
  锚点之后的未锚定尾部仍在保护范围外。见 [features/governance/audit-anchoring.md](features/governance/audit-anchoring.md)。

### 流式与断线续传（V0.2）
- 运行在独立任务中执行，客户端断开不会终止它（避免半途状态与"重连即重跑"）。
- 回放端点只读已落库事件，且受租户过滤与 `read` 权限约束。
- SQLite 开启 WAL，使运行任务写、回放端点读不互相阻塞。
- 增量文本不落库：这是有意的取舍（避免把每个 token 写进库），
  代价是重连拿不到断流前已显示的中间文本。

### 原列项的落地情况
（原列的跨租户管理员视图与计费已落地，见
[features/governance/admin-console.md](features/governance/admin-console.md) 与
[features/operations/cost-accounting.md](features/operations/cost-accounting.md)；
人工审批见 [features/workflows/hitl.md](features/workflows/hitl.md)。）

### OIDC / JWT（V0.2 已实现）
- 与 API Key 并存；凭据含两个点按 JWT 校验，否则按 API Key 查库。
- 只信任 IdP 的 JWKS（TTL 缓存 + 未知 kid 强制刷新），本地不保存公钥。
- 校验签名、`iss`、`aud`、`exp`、`nbf`；`sub/exp/iss/aud` 为必需字段。
- 角色取自 claim 且只接受已定义角色，非法值降级为默认角色（默认 `viewer`）。
- 局限：只做认证与租户归属（跨租户管理员视图见
  [features/governance/admin-console.md](features/governance/admin-console.md)）。

> 密钥引导：未配置 `BOOTSTRAP_ADMIN_API_KEY` 时，首次启动会自动生成管理员密钥并
> 打印到日志。**日志因此包含一个有效凭据**，请限制日志访问范围，并在生产环境显式配置
> `BOOTSTRAP_ADMIN_API_KEY` 以避免密钥出现在日志中。

## Sandbox Security（V0.3 已落地）

独立隔离环境；非 root（Windows 例外）；只读根文件系统；独立 workspace；
CPU、内存、PID、输出与总时间限制；默认禁网；不挂宿主机 Docker Socket；
不暴露云凭证与元数据服务；执行后清理 workspace 与容器。

容器 / gVisor / Firecracker 提供隔离边界。Rust 负责生命周期和资源控制，
不单独构成安全边界。当前三个后端都已实现：容器后端由 Docker / runsc 提供隔离，
microVM 后端由 Firecracker（KVM + 独立 guest 内核）提供隔离；Firecracker 后端
默认断网、不挂持久盘，且本仓未在真实 KVM 上做过端到端验证。

上线前仍需补齐：KMS 与密钥轮换、镜像与依赖扫描、成本控制、渗透测试，
以及更强的执行隔离。

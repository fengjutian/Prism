# 运行时配置管理（租户级）

> 对标对象：Octop「环境变量管理」（`api/routers/envs`；本仓功能清单里长期是
> 🟡「只有 `.env`」——见 `docs/features/planning/octop-feature-inventory.md`）
> 状态：**已实现**（后端：租户级覆盖 + 加密落库 + 热生效 + 审计留痕，
> 开关 `RUNTIME_SETTINGS_ENABLED` 默认关；前端：「组织 → 运行时配置」页）
> 界面：✅ 已做（见 §5.3）
> 目标版本：缺口补齐 W1（设计稿见 [gap-closing-plan.md](../planning/gap-closing-plan.md) §5.2）

## 1. 问题

配置只能改 `.env`，改完要**重启**。运维在界面上没有任何地方能调
「这个租户的上下文预算」「这个租户的工具轮次上限」——想改只能找能改服务器的人。

两个具体后果：

- **改一个参数要停一次服务**。`CONTEXT_MAX_CHARS` 调大一点，容器就得重启；
- **多租户共用一套参数**。`Settings`（`backend/app/core/config.py:76`）是
  **全局单例**（`backend/app/core/config.py:545`），一个租户想用更大的上下文预算，
  只能改全局值，连带影响所有租户。

## 2. 根因

**不是「把 `os.environ` 变成可写的」。**

仓库里读 `os.environ` 的那几处（`backend/app/services/integrations/plugins.py:277`、
`backend/app/services/integrations/mcp_client.py:85`、`backend/app/services/skills_catalog/skill_source.py:294`、
`backend/app/services/execution/egress_proxy.py:774`、`backend/app/services/skills_catalog/skill_package.py:162`）
是**子进程隔离的安全边界**：插件与 MCP 是第三方进程，刻意不继承宿主的
数据库连接串与模型密钥。把它们改成可写的，等于把宿主凭据交出去。

真正的配置读点是 pydantic 的 `Settings`，而它有两个先天限制：

1. **import 时加载一次**（`backend/app/core/config.py:545`）——改 `.env` 必须重启；
2. **跨租户**——它描述的是「这台机器 / 这个部署」，不是「这个租户」。

所以缺的不是「一个能写环境变量的接口」，而是**一层租户级的、能热生效的读取层**。

## 3. 方案

### 3.1 三层配置，运维的最终控制权在上

| 层 | 来源 | 谁改 | 优先级 |
|---|---|---|---|
| 显式环境变量 | `.env` / 进程环境 | 运维 | **最高** |
| 租户级覆盖 | `runtime_settings` 表 | 界面上的租户管理员 | 中 |
| `Settings` 默认值 | 代码 | 改代码的人 | 最低 |

「显式」是关键：只用了 pydantic 默认值的字段**不算**环境变量覆盖，
否则界面上的租户级配置永远不生效（每个字段都有默认值）。

**环境变量永远盖得过界面上的值**——那是运维的最终控制权：
界面上把上下文预算调大了，运维在环境变量里显式写过的值仍然说了算。

「显式」的判据是**`Settings` 构造时**哪些字段来自环境变量 / `.env`——
那份名单在导入时冻结（`backend/app/core/runtime_config.py` 的 `_ENV_EXPLICIT_KEYS`）。
不能直接读运行期的 `settings.model_fields_set`：给 `settings` 赋一次值，
pydantic 也会把字段名记进去，而赋值往往会被还原、**字段名却永久留下**——
「运行期临时改过一次」会被误当成「运维在环境变量里钉死了这个键」，
租户级覆盖就再也生效不了（仓库里不少测试就是临时改 `settings` 的）。

> ⚠️ **运维须知**：`.env` 里显式写了哪个键，哪个键就归环境变量管，界面改不动。
> `backend/.env.example` 里显式写了 `CONTEXT_MAX_CHARS`（`:17`）、
> `CONTEXT_SUMMARY_TRIGGER_RATIO`（`:21`）、`CONTEXT_SUMMARY_KEEP_MESSAGES`（`:23`）、
> `MEMORY_INJECT_LIMIT`（`:28`）、`KNOWLEDGE_TOP_K`（`:37`）、
> `MAX_TOOL_ITERATIONS`（`:46`）、`TOOL_RESULT_OFFLOAD_CHARS`（`:49`）、
> `SKILL_MAX_CHARS`（`:120`）——照抄 `.env.example` 的部署里，这 8 个键的界面值
> **不会生效**。想让界面接管某个键，先把 `.env` 里那一行注释掉。
> 列表接口的 `source` 字段会如实显示「来自环境变量」，界面上据此提示。


### 3.2 白名单：只开放行为参数

`backend/app/core/runtime_config.py` 的 `WHITELIST` 逐个列出可配置的键
（21 个：上下文预算、工具轮次、单次运行时长与工具次数上限、输出 token 上界、知识库召回条数……）。

- **凭据类键（`model_api_key` 等）不在白名单里**，写它们一律 422。
  凭据归 [secrets.md](../governance/secrets.md) 与供应商目录管；走这条路等于给界面开了一条
  「绕过 Secret 治理」的后门。
- 每个键都声明了类型与取值范围，越界或类型不对一律 422。
- 每个键都必须在 `Settings` 里有同名字段，否则就没有「环境变量 / 默认值」这一层。

其中 `max_run_seconds` / `max_tool_calls_per_run` / `max_repeated_tool_calls` 是
**运行时硬上限**，与 `max_tool_iterations`（模型往返轮次）不是一回事：

| 键 | 管什么 | 触发时 |
|---|---|---|
| `max_tool_iterations` | 模型 ⇄ 工具往返几轮 | 用 `max_iterations_message` 收尾 |
| `max_run_seconds` | 一次运行的**墙钟**（秒），0 = 关闭 | 用已有回答收尾 + `run.limit_reached` |
| `max_tool_calls_per_run` | 一次运行**真正执行**的工具次数，0 = 关闭 | 超出的调用不执行、回一条 error 结果，然后收尾 |
| `max_repeated_tool_calls` | 同一工具 + 同一组参数连续出现次数，0 = 关闭 | 超限的调用不再执行，本次运行提前结束 |

这四者在 `packages/harness/src/prism_harness/loop.py` 的 `LoopConfig` 上都是显式参数：harness 不认识
`settings`，适配器（`agent_harness._config()`）负责把运行时配置换算成它们。

**轮次与 token 预算要成对调。** 预算按「每次模型请求的上下文 token」**累加**：
同一段历史每轮都会重新计入，所以一次 500 轮的长任务，实际消耗是
「轮次 × 平均上下文 token」，不是「上下文窗口大小」。只把轮次调到 500、
预算还停在 200000 的话，会先在预算上看停（本轮实测：21 轮、约 21.7 万 token）。
`max_tool_iterations` 的白名单上限是 500（`runtime_config.py`），
配合的预算按每轮 1 万 token 估，500 轮约需 500 万。

### 3.3 值加密落库，列表接口不给明文

`runtime_settings` 表（`backend/app/models/entities.py:1637`，迁移见
`backend/alembic/versions/d4e1f7a92b30_add_gap_closing_schema.py:218`）
的 `value` 存的是**密文**：复用 `backend/app/services/governance/secrets.py:90` 的
AES-256-GCM 基建，AAD 绑定「租户 + 键」——把 A 租户的密文搬到 B 租户的同名条目下
会解密失败，而不是悄悄生效。

**没配 `SECRETS_KEY` 就不许写**（503，`backend/app/services/governance/secrets.py:61`），
绝不降级成明文：一次部署疏忽不该变成永久泄露。

列表接口 `GET /api/v1/runtime-settings` 只给 `has_value`（有没有租户级覆盖）
与 `source`（生效值来自哪一层），**没有值这个字段**——
与 `backend/app/services/model_providers/local_catalog.py:37` 的 `has_key` 同一套做法。

### 3.4 热生效：读取层 + 按租户失效的缓存

`backend/app/core/runtime_config.py` 是新增的**读取层**：

```python
runtime_config.get_setting("context_max_chars", tenant_id)   # 生效值
runtime_config.get_settings(tenant_id)                       # 全部白名单键
runtime_config.resolve("context_max_chars", tenant_id)       # 值 + 来源
```

`Settings` **一行没改**：它是全局的、跨租户的，租户级覆盖塞进去既做不到隔离
也做不到热生效。消费方改成调读取层，就拿到了租户级 + 热生效两个性质。

缓存按租户分区 `(tenant_id, key)`：写值时按租户失效，所以「改完立即生效」
不需要重启，也不需要等缓存过期（缓存 TTL 只是多副本部署时的兜底）。
环境变量层与默认值层**不缓存**：环境变量随时可能被改，它一旦被显式设置
就该立刻压过租户级覆盖。

### 3.5 接口

| 方法 | 路径 | 权限 | 说明 |
|---|---|---|---|
| GET | `/api/v1/runtime-settings` | `read` | 白名单全量 + 存储状态（**不含值**） |
| GET | `/api/v1/runtime-settings/effective` | `read` | 当前实际生效的值 |
| GET | `/api/v1/runtime-settings/{key}` | `read` | 单个键的存储状态 |
| PUT | `/api/v1/runtime-settings/{key}` | `write:policy` | 写入 / 覆盖租户级值 |
| DELETE | `/api/v1/runtime-settings/{key}` | `write:policy` | 删除覆盖，回到环境变量 |

路由在 `backend/app/api/v1/operations/runtime_settings.py`，写法照
`backend/app/api/v1/identity/preference.py:26`（`APIRouter(prefix="/api/v1")` +
`backend/app/api/deps.py:89` 的 `require_permission`）。
写权限用 `write:policy`（`backend/app/core/security.py:27`，只有 admin 有）：
改租户级行为参数是管理员的活，developer 与 viewer 不该碰。

### 3.6 审计：先审计后执行

改运行时配置是敏感操作，审计动作 `runtime_settings.update` /
`runtime_settings.delete`（`backend/app/services/audit/service.py:24`）。

**先审计后执行**：审计独立落库（先 commit），写操作随后失败也留痕；
被拒的写入（白名单外的键、类型不对、越界）留一条 `decision="deny"` 的审计——
「谁试图把凭据写进这条路」本身就是需要记的事。

审计**只记键与类型，不记值**。审计链的只追加保护见
`backend/app/services/audit/chain.py:150`。

### 3.7 租户隔离

`RuntimeSetting` 继承 `TenantScoped`（`backend/app/models/entities.py:15`），
ORM 层统一施加租户过滤（`backend/app/db/tenancy.py:24`）；服务层**另外**
显式带 `tenant_id == current_tenant()`——两道过滤缺一不可。

读取层只解析**当前租户上下文**里的覆盖值：传一个别的 `tenant_id` 进来，
一律按「本租户没有覆盖」处理（跨租户读不是这条路径提供的能力）。
每个请求从默认租户开始（`backend/app/api/middleware.py:40`），不会串租户。

## 4. 边界

- **开关默认关**：`RUNTIME_SETTINGS_ENABLED=false` 时，本模块的所有读取
  **逐字节等价于**直接读 `Settings`——不查库、不解密、不进缓存；
  接口一律 404（功能没开就当没有这个接口，不是 5xx）。
- **环境变量钉住的键，界面改不动**（见 §3.1 的运维须知）。界面上的值**仍然会记下来**
  （`has_value=true`），只是当前不生效；环境变量删掉之后它就会顶上来。
  列表接口的 `source` 字段说明当前生效值来自哪一层。
- **运行期改 `settings` 不算「显式环境变量」**。判据是导入时冻结的名单
  （见 §3.1），所以代码里临时 `settings.context_max_chars = 1500` 不会把
  租户级覆盖顶掉。
- **只对白名单开放**。白名单之外的行为参数要改，得先加进 `WHITELIST`——
  这是刻意的摩擦：白名单是「哪些参数允许界面控制」的公开承诺。
- **后台循环类参数不热生效**。`cron_tick_seconds` 在白名单里，但调度循环
  （`backend/app/services/scheduling/scheduler.py:135`）是**进程级**的，它读的是全局值，
  改租户级覆盖对它没有效果。这类参数要改，改的是进程配置（环境变量），
  不是租户级覆盖。
- **不提供明文读回**。落库的是密文，列表接口只给 `has_value`；
  想看当前生效的值看 `/runtime-settings/effective`（白名单里只有行为参数，
  没有凭据）。
- **换 `SECRETS_KEY` 会让已有密文解不开**——与 Secret 一样，密钥即数据。
- **不参与备份导出**。备份 payload 里不含运行时配置的密文。

## 5. 接线（已完成）

### 5.1 注册路由（已完成）

`backend/app/main.py` 已注册（import 段 + `include_router`）：

```python
from app.api.v1.operations.runtime_settings import router as runtime_settings_router
# ...
app.include_router(runtime_settings_router)
```

开关关闭时路由照样注册，但每个端点先 `require_enabled()` → 404：功能没开就当没有这个接口。

### 5.2 把消费方切到读取层（已完成）

白名单里的键原先各自读 `settings`（例如
`backend/app/services/agents/runtime/agent_runtime.py` 的 `context_max_chars`、
`backend/app/services/agents/runtime/agent_harness.py` 的 `max_tool_iterations`、
`backend/app/services/knowledge_base/knowledge.py` 的 `knowledge_top_k`、
`backend/app/services/usage_reporting/quota.py` 的 `model_max_output_tokens`）。
本轮已把**运行路径上**的消费者切到 `runtime_config.get_setting(key)`：
上下文预算 / token 预算 / 记忆注入 / 摘要触发与保留条数（`agent_runtime`）、
工具轮次 + 时长上限 + 工具次数上限（`agent_harness`）、输出 token 上界（`quota`）、
`knowledge_top_k`、`skill_max_chars`、`tool_result_offload_chars` 与模型调用超时（`gateway`）。

其余仍在读 `settings.<键>` 的代码不必逐个改：`app.core.config.settings` 是**租户感知代理**，
开关打开后白名单键统一走读取层（读失败时回退到默认值，不让请求 500）。

仍未覆盖的两类，刻意保留：`agent_system_prompt_max_chars` 只在 DTO 校验时读
（校验发生在请求外，拿不到稳定的租户上下文）；`cron_tick_seconds` 是进程级后台循环，
租户级覆盖对它没有意义。

### 5.3 前端界面（已完成）

前端已接：`frontend/src/features/organization/RuntimeSettingsPanel.tsx`
（组织页「运行时配置」页签，`write:policy` 才显示编辑动作）：

- 白名单表格 + 按 `value_type` 选控件（数字 / 开关 / 文本），按 `minimum/maximum` 校验；
- 显示 `source`（租户覆盖 / 环境变量 / 默认值）与 `has_value`；
- 被环境变量钉死的键禁用编辑；改完 / 清除后立即刷新生效值。

### 5.4 文档索引与接口契约

- `docs/features/README.md` 的功能索引里已有本文；
- `docs/api-contract.md` 列出这 5 个端点；端点已在 `main.py` 注册，
  `scripts/check_docs_contract.py` 的「写了但没有实现」检查不会命中。

## 6. 明确不做

- **不做「把 `os.environ` 变成可写的」**。那几处是子进程隔离的安全边界，
  不是配置读点（见 §2）。
- **不改 `Settings` 本身**。它是全局的、跨租户的；租户级覆盖是另一层。
- **不接受凭据类键**。`model_api_key`、`secrets_key`、`database_url` 这类
  走 Secret 与部署配置，不走这条路（422）。
- **不做明文读回接口**。列表只有 `has_value`。
- **不做「租户级覆盖进程级参数」的承诺**。调度器、索引 worker 这类后台循环
  是进程级的，租户级覆盖对它们没有意义（见 §4）。
- **不做跨租户读**。读取层只解析当前租户上下文的覆盖值。
- 界面只做「租户级覆盖」这一层：不改环境变量、不改 `Settings`、不改进程级参数。

## 7. 验证

`backend/tests/operations/test_runtime_settings.py`（21 条）：

- 默认关闭时所有 `Settings` 读取逐字节不变，接口 404；
- 开启后改白名单键**立即生效**（读取层立刻拿到新值），删除后回到环境变量；
- 值加密落库（密文里找不到明文）、列表接口不返回明文；
- 没配 `SECRETS_KEY` 写入 503 且不落库；
- **环境变量优先于界面值**（界面上的值仍然记下来，`source` 如实显示来自环境变量）；
  环境变量未显式设置时界面值生效；运行期改 `settings` 不算「显式环境变量」；
- 非白名单键 422 且不落库；类型不符 / 越界 422；
- 跨租户隔离（A 改不动 B，两个租户各有一行；按别的租户读一次也不会污染缓存）；
- 审计留痕（`runtime_settings.update`，含被拒写入的 `decision="deny"`，
  审计里不记值）；
- 只有 admin 能写（viewer 403）；只读角色能看配置状态。

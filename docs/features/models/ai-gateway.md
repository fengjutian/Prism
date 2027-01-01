# AI 网关改造：provider 路由 / 请求韧性 / token 配额

<!-- acceptance: semantic-cache status: implemented -->
验收状态：**语义缓存已落地**（[验收证据](../../acceptance/evidence/semantic-cache.md)）

<!-- acceptance: prompt-firewall status: implemented -->
验收状态：**Prompt 防火墙已落地**（[验收证据](../../acceptance/evidence/prompt-firewall.md)）

> 状态：**P0–P3 已实现；P4 已实现**（入站 OpenAI 兼容层、Redis 熔断、可选 tiktoken、Redis 版 token 配额）
> 对标：LiteLLM Router 的 fallback/quota 语义、Octop `infra/connectors/gateway`（多上游接入）
> 起点：[local-model-ollama.md](local-model-ollama.md)、[model-discovery.md](model-discovery.md)、[usage-report.md](../operations/usage-report.md)
>
> **代码位置**：
> `backend/app/services/model_providers/registry.py`（上游清单与路由）、
> `backend/app/services/model_providers/gateway.py`（网关本体）、
> `backend/app/services/model_providers/circuit.py`（熔断）、
> `backend/app/services/usage_reporting/quota.py`（预留 / 结算 / 回收）。
>
> §1–§3 保留的是**改造前**的问题分析（照着它能读出每个设计决定的来由）；
> §4 起的方案描述已按实现校正，**与本文初稿有出入的地方在 §10 列明**。

## 1. 改造前的现状

模型调用层今天是"一个进程、一个上游"：

| 能力 | 今天 | 位置 |
|---|---|---|
| 选路 | `MODEL_PROVIDER` 三选一，全局单例 | `services/model_providers/model_gateway.py:446` |
| 上游协议 | OpenAI 兼容 SSE / Ollama NDJSON | 两个独立 provider |
| 重试 | 只有 `stream_options` 被 400 时的一次内部重试 | `model_gateway.py:265-284` |
| 超时 | 一个全局 `MODEL_TIMEOUT_SECONDS` | `core/config.py:35` |
| 熔断 / 降级 | 无 | — |
| 配额 | 24 小时内"运行次数"，按 API Key | `services/governance/rate_limit.py:181` |
| 用量 | 事后从 `runs` 表聚合 token | `services/usage_reporting/usage.py` |

它作为**适配层**是合格的（协议差异处理得比多数项目细），但作为**网关**缺三件事：多上游、失败韧性、事前配额。

## 2. 问题

### 2.1 一个模型名只能落到一个上游

`get_model_provider()` 只读全局配置，`Agent.model` 只是个字符串，没有任何"这个模型该发给谁"的映射。后果：

- 想同时用 GPT-4o 和本地 Qwen，只能改环境变量重启；
- 换上游要做数据迁移（历史 `runs.model` 的语义会漂移）；
- 一个上游挂了，整个平台没有模型可用——没有降级路径。

### 2.2 失败只能整条报错

`_stream_once()` 收到 5xx 直接抛 `AppError` 502（`model_gateway.py:311`），上游一次抖动就是用户的一次失败。限流 429 也一样：没有退避、没有 `Retry-After` 处理。

### 2.3 配额口径错了，而且可以被绕过

今天 `enforce_run_quota()` 数的是**运行次数**，且只在 HTTP 入口检查：

```python
# routes.py:347 / :407，channel_routes.py:48
enforce_run_quota(db, principal.key_id)
```

三个具体漏洞：

1. **一次运行可能触发 N 次模型调用**。工具循环 `for iteration in range(1, max_tool_iterations + 1)`（`agent_runtime.py:260`）每轮都调一次模型，默认上限 24 轮 → 一次"运行"最多 25 次模型请求，配额看不见。
2. **不经过 HTTP 入口的调用完全不计数**：
   - 子代理 `AgentRuntime().respond()`（`subagents.py:84`）
   - 定时任务（`cron_scheduler.py:57`）
   - 记忆提炼直接 `get_model_provider()`（`memory_routes.py:221`）——连 `Run` 都不产生，用量报表里完全不可见
   - 摘要压缩（`summarizer.py:52`）在同一次运行内额外调模型，token 计入运行但配额不感知
3. **`key_id is None` 直接放行**（`rate_limit.py:183`）。定时任务与内部调用正是 `key_id=None`，等于内部路径无配额。

另外"先查后扣"本身有竞态：两个并发请求都读到 `used < limit`，都能通过。

## 3. 根因

三件事被塞进了一个函数：**谁提供服务**（provider 选路）、**怎么失败**（韧性策略）、**能不能用**（配额）都绑在 `settings.model_*` 这个全局单例上。所以任何一项要变，都只能改配置 + 重启。

正确切分是三层，且**下层不知道上层存在**：

```
AgentRuntime / 记忆提炼 / 子代理 / 定时任务
        │  只认 logical model id
        ▼
┌──────────────────────────────────────────┐
│ Gateway（新）：配额闸门 → 选路 → 韧性 → 结算 │
└──────────────────────────────────────────┘
        │  只认 binding（base_url + key + 协议）
        ▼
Provider（不变）：OpenAI 兼容 / Ollama / Mock，单次请求，不重试、不计配额
```

Provider 保持"笨"是这次改造最重要的约束：重试涉及"是否已经吐过字"，只有网关层知道；配额涉及跨请求状态，也只有网关层有。

## 4. 方案

### 4.1 Provider 注册表与路由

**配置仍只走环境变量**——与 MCP 的立场一致（`core/config.py:10-13`：凭据属于运维配置，不接受 API 写入，否则 `write:tools` 就等于任意代码执行）。数据库里只放**非敏感**的路由规则与配额，密钥永远不进库。

```bash
# 上游清单：id → 连接信息
MODEL_PROVIDERS='{
  "openai":    {"kind": "openai_compatible", "base_url": "https://api.openai.com/v1", "api_key": "sk-...", "timeout_seconds": 60},
  "dashscope": {"kind": "openai_compatible", "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1", "api_key": "sk-..."},
  "local":     {"kind": "ollama", "base_url": "http://127.0.0.1:11434"}
}'

# 路由规则：按声明顺序**首个命中**生效，末条 * 是兜底
MODEL_ROUTES='[
  {"match": "gpt-4o*",  "provider": "openai",    "model": "gpt-4o-mini"},
  {"match": "qwen*",    "provider": "dashscope"},
  {"match": "local-*",  "provider": "local",      "model": "qwen2.5:7b"},
  {"match": "*",        "provider": "local",      "model": "qwen2.5:7b",
   "fallbacks": [{"provider": "dashscope", "model": "qwen-plus"}]}
]'
```

规则语义（写清楚，避免歧义）：

| 字段 | 语义 |
|---|---|
| `match` | 精确 id 或尾部通配 `prefix*`；`*` 表示默认。**不做正则**（配置里的正则等于半个执行面） |
| `provider` | 必须是 `MODEL_PROVIDERS` 的 key，启动时校验，写错直接启动失败 |
| `model` | 上游真实模型名；省略则把 logical id 原样透传 |
| `fallbacks` | 候选链，仅用于**首 token 之前**的失败（见 4.2） |

**匹配顺序是「精确 > 前缀 > 通配」，同一优先级按声明顺序**——
不是「按声明顺序首个命中」。理由：`{"match": "*"}` 放在规则列表的哪个位置
都只应该当兜底；按声明顺序的话，写在最前面就会把一切都吃掉。
（本文初稿写的是声明优先，与 §8 的验收清单冲突，实现按验收清单走，
见 §10。）

**兼容策略（硬要求）**：`MODEL_PROVIDERS` 为空时，用现有的 `MODEL_PROVIDER` / `MODEL_BASE_URL` / `MODEL_API_KEY` / `OLLAMA_BASE_URL` 合成一个等价的上游（id 固定为 `default`），`get_model_provider()` 保留为返回默认 binding 的兼容垫片。现有测试与部署**零改动**。新增开关 `GATEWAY_ROUTING_ENABLED`（默认 true，但配置为空时等价于旧行为）。

**`Agent.model` 保持逻辑 id**：`runs.model` 记逻辑 id（报表口径不变），新增 `runs.provider_id` 记实际上游。两者分开，换上游不会污染历史报表。

**能力标记的歧义**：`MODEL_CAPABILITIES` 今天按模型 id 索引（`config.py:30`），同一 id 出现在两个上游时无法区分。查找顺序改为 `"provider/model"` → `"model"`，两者都可配，旧配置继续生效。

### 4.2 请求韧性：重试 / 截止时间 / 熔断

**重试的唯一合法边界是"还没有向客户端吐过任何字节"。** 一旦 `TextDelta` 已经 yield 出去，重试就会让客户端看到重复或拼接错误的内容。因此：

```
gateway.stream():
  for candidate in [primary] + fallbacks:
      if circuit_open(candidate): continue
      try:
          events = candidate.provider.stream(...)   # 单次，不重试
          first = await anext(events)               # 先自我消费一个事件
          yield first
          async for e in events: yield e            # 此后不再重试
          return
      except Retryable as exc:
          if 已经 yield 过: raise  # 只可能发生在首次之后，直接失败
          continue / backoff 重试同一 candidate
```

- **可重试**：`ConnectError`、`ReadTimeout`、429、500/502/503/504。429 尊重 `Retry-After`（上限 5s）。
- **不可重试**：400/401/403/404/422——这是配置错（key 错、模型名错、能力不允许），重试只会把问题拖成超时。
- **候选资格**：进熔断和尝试之前先看能力。带图请求要求候选的模型能力 `vision=true` 且上游协议支持图片；配置了 `max_input_tokens` 时，估算输入超过其 90% 的候选也跳过。跳过一个候选不等于整次失败，链上还有符合条件的就继续试；全都不符合时分别返回 422（图片）或 413（上下文）并说明原因。
- **尝试预算**：`MODEL_RETRY_MAX_ATTEMPTS`（默认 2，即最多 1 次重试），退避 `200ms * 2^n + jitter`，上限 2s。
- **总截止时间**：`MODEL_REQUEST_DEADLINE_SECONDS`（默认沿用 `MODEL_TIMEOUT_SECONDS`）。Agent 回合也使用这一预算，不再另设更短的隐藏上限。每次尝试的超时 = `min(binding.timeout, 剩余预算)`；剩余不足 5s 时不再发起新尝试，直接报 504。
- **流空闲超时**：`MODEL_IDLE_TIMEOUT_SECONDS`（默认 90s）只在相邻流事件之间计时，推理 token 持续返回时会不断重置；总时长此时只受上面的总截止时间约束。
- **熔断**：按 `(provider_id, upstream_model)` 维度，进程内滑动窗口 30s，样本 ≥ 20 且错误率 > 50% 打开，冷却 15s 后半开放 1 个探测请求。打开期间跳过该候选、走 `fallbacks`；全部打开 → 503 `model_unavailable`（新增 `ErrorCode`，语义比 502 明确）。
- **`_UsageFieldRejected` 不算一次尝试**：它是同一个 candidate 内的协议协商，没有退避、不计入 attempts。

熔断状态是**进程内**的：多 worker 下每个进程各自判断。要跨副本共享得换成 Redis 计数器（与 `rate_limit.py` 的 backend 抽象同构），这一版不做，但接口按 `CircuitBreaker` 协议写，留好替换点。

### 4.3 配额闸门：预估 → 预留 → 结算

分两层，**语义不同**：

#### L1 运行预算（软，per run）

`MAX_TOKENS_PER_RUN`（默认 200000）。在工具循环每轮结束后检查已消耗 token；超预算则**停止工具循环**，用当前回答收尾，产出一个 `run.budget_exhausted` 事件，运行状态仍算 succeeded。这是"别让一个死循环烧穿账户"的保险丝，不是错误。

#### L2 窗口配额（硬，per key / tenant / agent）

核心是把"事后统计"变成"事前预留 + 事后结算"：

```
reserve(scope, est) ──→ 拿到 reservation，才能调模型
        │
        ├── 成功且有 usage：settle(actual)，释放多余预留
        ├── 成功但上游没报 usage：按预留额 settle（保守，记 usage_source=reserved）
        ├── 首 token 前失败：release(100%)
        └── 首 token 后失败：按预留额 settle（不知道用了多少，不能当 0）
```

**预估公式**：`est = ceil(prompt_chars / 3.2) + MODEL_MAX_OUTPUT_TOKENS`（默认 2048）。这是**上界估计**，只用做准入门槛，不是计费依据——模型返回真实 usage 后立即用真实值结算，报表仍报真实值，预估绝不写进 `runs.prompt_tokens`。

**并发正确性**靠一条原子 UPDATE，而不是"先查后写"：

```sql
UPDATE quota_ledger
   SET reserved_tokens = reserved_tokens + :est
 WHERE id = :ledger_id
   AND consumed_tokens + reserved_tokens + :est <= limit_tokens
```

受影响行数为 0 就是超限。SQLite 下用 `BEGIN IMMEDIATE` 串行化写入（写锁即事实上的互斥），PG 下靠行锁；两种方言行为一致，沿用现有"聚合放 Python"的思路不成立在这里——原子性必须由数据库给。

**作用域回退**：`key` → `user` → `agent` → `tenant` → `global`，**先命中先用**
（不做「多个层级都要满足」的交集——更具体的层级通常是更紧的那个，
交集会让「给某个密钥单独放宽」这种常见操作反而无效）。
`user` 这一层解决「同一个人有多把 API Key，换密钥绕过 key 级配额」的问题；
这条直接堵住 §2.3 的漏洞 3：`key_id is None` 时落到租户配额，而不是放行。

**配额表**（新）：

```python
class QuotaLimit(TenantScoped):     # 上限配置
    scope_type: str                 # key | user | agent | tenant | global
    scope_id: str
    window_kind: str                # hour | day | month
    limit_tokens: int
    limit_runs: int | None

class QuotaLedger(TenantScoped):    # 当前窗口的实时状态
    scope_type / scope_id / window_kind / window_start
    reserved_tokens / consumed_tokens
    reserved_runs / consumed_runs
    # UNIQUE(tenant_id, scope_type, scope_id, window_kind, window_start)

class QuotaReservation(TenantScoped):  # 一次运行的预留凭证
    id / run_id / ledger_id / reserved_tokens / settled_tokens
    state: held | settled | released | expired
    created_at / expires_at
```

**预留的归属**：`run_id` 做键，所以 HITL 审批挂起后**续跑同一个 run 不重复预留**（`resume()` 走 `agent_runtime.py:757`，`_resume_state()` 在 `:698` 复用原 `run_id`）。子代理、定时任务、记忆提炼都走同一条 `reserve()`，其中记忆提炼没有 `Run`，用 `run_id = "distill_<ulid>"` 并在结束时立即结算。

**回收**：`expires_at` 到点仍为 `held` 的预留由后台循环释放（照抄 `knowledge_index/worker.py` 的 tick 模式，`KNOWLEDGE_INDEX_TICK_SECONDS` 那套）。否则进程崩溃会永久占住额度。

**保留旧配额**：24 小时运行次数仍然检查——它便宜、能挡住脚本刷运行，和新配额是叠加关系而不是替代。

## 5. 新增配置

| 变量 | 默认 | 说明 |
|---|---|---|
| `MODEL_PROVIDERS` | `{}` | 上游清单（JSON），空 = 用旧配置合成单上游 |
| `MODEL_ROUTES` | `[]` | 路由规则（JSON 数组），空 = 落到清单里的第一个上游 |
| `MODEL_RETRY_MAX_ATTEMPTS` | `2` | 含首次，最多 1 次重试 |
| `MODEL_RETRY_BACKOFF_MS` | `200` | 指数退避基数 |
| `MODEL_REQUEST_DEADLINE_SECONDS` | `0` | 0 = 沿用 `MODEL_TIMEOUT_SECONDS` |
| `MODEL_MAX_OUTPUT_TOKENS` | `2048` | 预估上界，同时用于预留 |
| `MAX_TOKENS_PER_RUN` | `200000` | 运行预算（L1），0 = 关 |
| `GATEWAY_CIRCUIT_WINDOW_SECONDS` | `30` | 熔断滑动窗口 |
| `GATEWAY_CIRCUIT_MIN_SAMPLES` | `20` | 熔断最少样本数 |
| `GATEWAY_CIRCUIT_ERROR_RATE` | `0.5` | 熔断错误率阈值 |
| `GATEWAY_CIRCUIT_COOLDOWN_SECONDS` | `15` | 熔断冷却 |
| `QUOTA_ENABLED` | `true` | 硬配额总开关，便于灰度 |
| `QUOTA_RESERVATION_TTL_SECONDS` | `3600` | 预留有效期（超时未结算会被回收） |
| `QUOTA_RECLAIM_ENABLED` | `true` | 是否启动回收循环 |
| `QUOTA_RECLAIM_TICK_SECONDS` | `60` | 回收循环间隔 |
| `QUOTA_KEY_DAILY_TOKENS` | `0` | 数据库里没有对应限额时的默认值，0 = 不限 |
| `QUOTA_AGENT_DAILY_TOKENS` | `0` | 同上 |
| `QUOTA_TENANT_DAILY_TOKENS` | `0` | 同上 |
| `QUOTA_GLOBAL_DAILY_TOKENS` | `0` | 同上 |

上游清单与路由规则**只走环境变量**，不接受 API 写入；配额上限的**数字**
进库（`POST /api/v1/gateway/quota/limits`），凭据永远不进库。

## 6. 代码改动清单

| 文件 | 改动 |
|---|---|
| `backend/app/services/model_providers/registry.py` | **新增**：`ProviderSpec` / `ModelRoute` / 规则匹配 / 启动期校验 / 兼容合成上游 |
| `backend/app/services/model_providers/gateway.py` | **新增**：配额闸门 → 选路 → 重试/熔断 → 结算，`stream()` 唯一入口 |
| `backend/app/services/model_providers/circuit.py` | **新增**：进程内熔断器（协议化，便于换 Redis） |
| `backend/app/services/model_providers/model_connection.py` | `openai_connection()` 改为可接收 binding；`require_vision_model()` 支持按上游判断 |
| `backend/app/services/model_providers/model_gateway.py` | provider 内部实现不动；`get_model_provider()` 降级为兼容垫片并标 deprecated；`ModelReply` 增加 `provider_id` / `usage_source`；上游状态码与 `Retry-After` 透出到 `AppError.details` |
| `backend/app/services/model_providers/ollama_provider.py` | 支持按 binding 指定 base_url 与超时；上游状态码透出 |
| `backend/app/services/agents/runtime/agent_runtime.py` | 三处 `get_model_provider()` 改为走 `Gateway`；工具循环里插入 L1 预算检查；`runs.provider_id` / `runs.usage_source` 落库 |
| `backend/app/services/usage_reporting/quota.py` | **新增**：`reserve` / `settle` / `release` / `expire_stale` / `current_status` |
| `backend/app/api/v1/knowledge/memory.py` | 记忆提炼改走 Gateway（原来是一条绕过配额的暗路） |
| `backend/app/services/conversations/summarizer.py` | 不改签名——网关本身就是 `ModelProvider`，直接传进去 |
| `backend/app/models/entities.py` | 3 张配额表；`runs` 加 `provider_id`、`usage_source`（可空，不回填） |
| `backend/alembic/versions/c7d2e8b3a415_add_gateway_quota.py` | **新增**：建表 + 加列 + 索引 |
| `backend/app/services/usage_reporting/usage.py` | `DIMENSIONS` 增加 `provider`；分解按 `runs.provider_id` |
| `backend/app/api/v1/operations/usage.py` | 新增 `GET /api/v1/usage/quota`：当前窗口 used/limit/resets_at |
| `backend/app/api/v1/integrations/gateway.py` | **新增**：`GET /api/v1/gateway/providers`（密钥打码、熔断状态、命中规则）、配额上限的增删查，`write:tools` 权限 |
| `backend/app/core/errors.py` | 新增 `MODEL_UNAVAILABLE`(503) |
| `backend/app/main.py` | 注册网关路由；启动配额回收循环 |
| `frontend/src/features/usage/UsagePanel.tsx` | 配额进度条 + provider 维度 |

## 7. 分期与验收

| 期 | 内容 | 状态 |
|---|---|---|
| **P0** 路由 | registry + 规则匹配 + `runs.provider_id` + 兼容垫片 | ✅ 已实现 |
| **P1** 韧性 | 重试边界、截止时间、熔断、`model_unavailable` | ✅ 已实现 |
| **P2** 配额 | 3 张表 + `reserve/settle/release` + 各调用方接入 + 迁移 | ✅ 已实现 |
| **P3** 观测 | 配额/上游只读接口、`provider` 维度、前端配额条 | ✅ 已实现 |
| **P4**（可选） | 入站 `/v1/chat/completions` 兼容层、价格表与金额、Redis 版熔断/配额 | ✅ 入站兼容层、Redis 熔断、可选 tiktoken、Redis 版 token 配额已实现（`GATEWAY_QUOTA_BACKEND=redis`，默认仍为 DB 事务配额，见 §11） |

## 8. 测试

单元（`httpx.MockTransport`，不需要真上游），见
`backend/tests/integrations/test_gateway.py`：

- 规则：精确 > 前缀 > `*`；未知模型落兜底；非法 `provider` 构建即失败；
  `MODEL_PROVIDERS` 为空时合成兼容上游；
- 重试：首 token 前失败重试一次且客户端只看到一份文本；首 token 后失败**不**重试
  （断言只发一次请求）；400 这类配置错不重试；429 带 `Retry-After` 时退避封顶 5 秒；
- 熔断：连续失败达到阈值打开；打开后跳过该候选走 fallback；全开返回 503；
- 配额：`limit=10`、并发 20 个 `reserve(est=1)` 恰好 10 个成功（线程 + 原子 UPDATE）；
  `settle(actual < reserved)` 释放差额；`usage=None` 时按 `reserved` 记账；
  过期预留被回收；同一个 run 的运行数只记一次；
- 集成：Agent 运行、记忆提炼都会被配额计入；`runs.provider_id` / `usage_source` 落库；
  报表能按 provider 维度拆；`/gateway/providers` 密钥打码且需要 `write:tools`。

## 9. 风险与不做什么

**风险**

- **首 token 后不可重试**是硬约束，不是偷懒。想在"更早"建立重试能力，就得让上游支持幂等重放，不在本次范围。
- **SQLite 写竞争**：配额 UPDATE 是写事务，高并发会撞 `database is locked`。
  缓解：预留**与调用方共用事务**（见 `services/usage_reporting/quota.py` 的「事务边界」），
  账本首次创建用 SAVEPOINT 兜住唯一约束冲突；生产多副本应换 PG（`DATABASE_URL` 已支持）。
- **配额写占用调用方的写锁**：SQLite 下配额写入与业务写入在同一个事务里，
  所以它**不会**比改造前多占一把锁（运行时本来就在事务里）。
  反过来说，**配额不能用独立连接写**——那会和运行时互等写锁。
- **多进程配额不精确**：SQLite 下"恰好 limit"只在单写者模型下成立；多 worker 时是"接近"，
  需要在 README 里说明而不是假装精确。
- **`provider_id` 与 `model` 双写**：换路由后历史 `runs` 的 `provider_id` 为空，报表要能显示"未知上游"，不能当成一个假 provider 计入分解。
- **预估偏差**：`chars/3.2` 对中文偏乐观、对代码偏保守；这是准入门槛，不影响结算与报表。要不要按模型配 tokenizer 留给 P4。
- **失败的运行不计入配额**：配额与调用方同事务，运行失败时 `finalize_failure` 的
  rollback 会把这次预留一起回滚。这与用量报表口径一致（没上报 token 的运行本来就不进报表），
  但它意味着「失败的运行消耗了多少」看不到——要看到就得给失败运行也记账，那是另一个决定。

**不做什么**（明确防止范围膨胀；原列在此的语义缓存与 prompt 防火墙已落地，见 2、3）

1. **入站 OpenAI 兼容代理**：P4 已作为**单独立项**落地（见 §11），默认关闭；
   它复用平台 API Key、`write:agents` 权限与现有配额/熔断，不是“把任意客户端无鉴权代理到上游”。
2. **语义缓存已落地**（V1.2）：按 Agent opt-in + 全局开关，只缓存无工具/无检索、低温度的
   确定性请求；配置指纹（模型 + 实际 system prompt）保证改提示词或技能后自然失效。
   见 [semantic-cache.md](semantic-cache.md)。
3. **Prompt 防火墙已落地**（V1.2）：独立的 guardrail 层，接在 `agent_runtime` 的请求前/响应后；
   租户级策略支持 block / redact / log，模型 rail 与 grounding rail 已接（第三方 HTTP 分类器未接）。
   见 [guardrails.md](../governance/guardrails.md)。
4. **不把密钥搬进数据库**：与 MCP 的既有立场一致；没有 `write:*` 能写凭据的 API。
5. **金额口径已落地**（价格表 + `RunCost` + 覆盖率，见
   [cost-accounting.md](../operations/cost-accounting.md)）；不在网关里做预算/告警。
6. **精确 tokenizer 默认不做**：P4 起 `GATEWAY_TOKENIZER=tiktoken` 可显式开启，
   缺依赖时自动回退字符口径；默认仍是 `chars/3.2`，不改变准入语义。
7. **不改既有 provider 的协议语义**：重试、熔断、配额全在网关层，provider 仍然
   "一次请求、不重试、不计额度"。唯一动到 provider 的是**把上游状态码与 `Retry-After`
   原样透出**——网关要靠它区分「该重试」与「重试也没用」，压成 502 的话
   所有 4xx 都会被当成可重试。

## 10. 与本文初稿的出入

实现过程中有三处与初稿不一致，按「哪个更站得住」选了，并记在这里：

| 项 | 初稿 | 实现 | 为什么 |
|---|---|---|---|
| 规则匹配顺序 | 按声明顺序首个命中 | **精确 > 前缀 > 通配**，同优先级按声明顺序 | 初稿自己的验收清单写的是「精确 > 前缀 > `*`」，两处冲突时按验收清单走。按声明顺序的话，`{"match": "*"}` 写在前面就会吃掉一切 |
| 作用域回退 | key → tenant → global | **key → user → agent → tenant → global** | 多出 user、agent 两层粒度（限额表本来就有 agent 作用域），更具体的先用；没有 key 的内部调用仍然落到用户 / 租户配额，§2.3 的漏洞照样堵住 |
| 配额的事务边界 | 预留单独提交 | **与调用方共用事务** | 独立连接会跟运行时抢 SQLite 写锁，变成「运行时等模型、模型等配额」。共用事务后没有第二个连接，也就没有这个死锁；代价是失败的运行会随 rollback 一起不计（见 §9） |

另外补了两件初稿没写、但没有它们功能就不完整的事：

1. **配额上限的管理接口**（`POST /api/v1/gateway/quota/limits` 等）。没有它，
   数据库里的限额表没人能写，配额就永远不生效。
2. **`provider_status` 与 `retry_after` 透出**。见 §9 的「不做什么」第 7 条。

## 11. P4 实现记录（入站兼容层）

### 11.1 路由与鉴权

- `POST /v1/chat/completions`，默认关闭（`GATEWAY_INBOUND_ENABLED=false`），
  `include_in_schema=False`，不进 OpenAPI / 前端契约。
- 复用平台 API Key：`Authorization: Bearer oak_...`，要求 `write:agents`；
  租户与 `key_id` 来自 `Principal`，配额按 key 维度预留。
- 每密钥每分钟限流 `GATEWAY_INBOUND_RATE_LIMIT_PER_MINUTE`（默认 60，0 = 关），
  走现有 memory / Redis 限流后端。

### 11.2 请求/响应

- 支持 `model` / `messages` / `tools` / `stream`；`n>1` 明确 400。
- 非流式返回标准 `chat.completion`（含 `usage`），流式返回 SSE
  `chat.completion.chunk` + `data: [DONE]`。
- `temperature` / `max_tokens` 等采样参数接收但不转发（Gateway 的 `stream()`
  尚不暴露采样参数）；文本与工具调用可透出，工具调用的流式增量暂不做。
- 上游错误转成 OpenAI `{"error": {...}}` 形状，不再返回平台 `ErrorEnvelope`。

### 11.3 Redis 熔断与 tokenizer

- `GATEWAY_CIRCUIT_BACKEND=redis` 时用 `RedisCircuitBreaker`：固定窗口计数、
  `SET NX EX` 半开单探测；Redis 不可用自动回退进程内实现，不让服务起不来。
- `GATEWAY_TOKENIZER=tiktoken` 且装了可选依赖时用 `cl100k_base`；
  缺依赖静默回退 `chars/3.2`，默认行为不变。
- **Redis 版 token 配额**：`GATEWAY_QUOTA_BACKEND=redis` 时用 `quota_redis.py` 做原子准入
  （Redis 哈希保存 consumed/reserved/runs，`WATCH` 事务避免并发超卖），DB 账本仍同步落库供报表与
  预留记录使用；`settle` / `release` / 过期回收会同时调整 Redis 计数，进程崩溃时由预留 TTL 兜底。
  Redis 不可用时回退 DB 条件更新，不让服务起不来。默认 `db`，行为与改造前一致。

### 11.4 测试

- `tests/integrations/test_openai_compat.py`：非流式、SSE、关闭 404、`n>1` 400、
  上游错误形状。
- `tests/models/test_circuit_redis.py`：阈值打开、半开单探测、成功复位、快照。
- `tests/models/test_tokenizer.py`：字符口径不变、tiktoken 注入、缺依赖回退。

# AI 网关改造：provider 路由 / 请求韧性 / token 配额

> 状态：**设计稿（未实现）**
> 对标：LiteLLM Router 的 fallback/quota 语义、Octop `infra/connectors/gateway`（多上游接入）
> 起点：[local-model-ollama.md](local-model-ollama.md)、[model-discovery.md](model-discovery.md)、[usage-report.md](usage-report.md)

## 1. 现状

模型调用层今天是"一个进程、一个上游"：

| 能力 | 今天 | 位置 |
|---|---|---|
| 选路 | `MODEL_PROVIDER` 三选一，全局单例 | `services/model_providers/model_gateway.py:446` |
| 上游协议 | OpenAI 兼容 SSE / Ollama NDJSON | 两个独立 provider |
| 重试 | 只有 `stream_options` 被 400 时的一次内部重试 | `model_gateway.py:265-284` |
| 超时 | 一个全局 `MODEL_TIMEOUT_SECONDS` | `core/config.py:35` |
| 熔断 / 降级 | 无 | — |
| 配额 | 24 小时内"运行次数"，按 API Key | `services/rate_limit.py:181` |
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

1. **一次运行可能触发 N 次模型调用**。工具循环 `for iteration in range(1, max_tool_iterations + 1)`（`agent_runtime.py:260`）每轮都调一次模型，默认上限 4 轮 → 一次"运行"最多 5 次模型请求，成本差 5 倍，配额看不见。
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

**兼容策略（硬要求）**：`MODEL_PROVIDERS` 为空时，用现有的 `MODEL_PROVIDER` / `MODEL_BASE_URL` / `MODEL_API_KEY` / `OLLAMA_BASE_URL` 合成一个等价的上游，`get_model_provider()` 保留为返回默认 binding 的兼容垫片。现有测试与部署**零改动**。新增开关 `GATEWAY_ROUTING_ENABLED`（默认 true，但配置为空时等价于旧行为）。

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
- **尝试预算**：`MODEL_RETRY_MAX_ATTEMPTS`（默认 2，即最多 1 次重试），退避 `200ms * 2^n + jitter`，上限 2s。
- **总截止时间**：`MODEL_REQUEST_DEADLINE_SECONDS`（默认沿用 `MODEL_TIMEOUT_SECONDS`）。每次尝试的超时 = `min(binding.timeout, 剩余预算)`；剩余不足 5s 时不再发起新尝试，直接报 504。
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

**作用域回退**：`key` → `tenant` → `global`。这一条直接堵住 §2.3 的漏洞 3：`key_id is None` 时落到租户配额，而不是放行。

**配额表**（新）：

```python
class QuotaLimit(TenantScoped):     # 上限配置
    scope_type: str                 # key | tenant | agent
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
| `MODEL_ROUTES` | `[]` | 路由规则（JSON 数组），空 = 单上游兜底 |
| `MODEL_RETRY_MAX_ATTEMPTS` | `2` | 含首次，最多 1 次重试 |
| `MODEL_RETRY_BACKOFF_MS` | `200` | 指数退避基数 |
| `MODEL_REQUEST_DEADLINE_SECONDS` | `0` | 0 = 沿用 `MODEL_TIMEOUT_SECONDS` |
| `MODEL_MAX_OUTPUT_TOKENS` | `2048` | 预估上界，同时用于预留 |
| `MAX_TOKENS_PER_RUN` | `200000` | 运行预算（L1），0 = 关 |
| `GATEWAY_CIRCUIT_*` | 见 4.2 | 窗口/阈值/冷却 |
| `QUOTA_ENABLED` | `true` | 硬配额总开关，便于灰度 |

## 6. 代码改动清单

| 文件 | 改动 |
|---|---|
| `services/model_providers/registry.py` | **新增**：`ProviderSpec` / `ModelRoute` / 规则匹配 / 启动期校验 |
| `services/model_providers/gateway.py` | **新增**：配额闸门 → 选路 → 重试/熔断 → 结算，`stream()` 唯一入口 |
| `services/model_providers/circuit.py` | **新增**：进程内熔断器（协议化，便于换 Redis） |
| `services/model_providers/model_connection.py` | `openai_connection()` 改为接收 binding，不再读全局 settings |
| `model_gateway.py` | provider 内部实现不动；`get_model_provider()` 降级为兼容垫片并标 deprecated |
| `services/agent_runtime.py` | 三处 `get_model_provider()`（255/614/844）改为 `Gateway.stream()`；工具循环里插入 L1 预算检查；结算挂在 `_accumulate_usage`（:114）旁 |
| `services/quota.py` | **新增**：`reserve` / `settle` / `release` / `expire_stale` |
| `services/subagents.py`、`services/cron_scheduler.py`、`api/memory_routes.py`、`services/summarizer.py` | 改走 Gateway，消除 §2.3 的绕过路径 |
| `models/entities.py` | 3 张配额表；`runs` 加 `provider_id`、`usage_source`（可空，不回填） |
| `alembic/versions/xxxx_gateway_quota.py` | **新增**：建表 + 加列 + 索引 |
| `services/usage_reporting/usage.py` | `DIMENSIONS` 增加 `provider`（:31）；分解按 `runs.provider_id` |
| `api/usage_routes.py` | 新增 `GET /api/v1/usage/quota`：当前窗口 used/limit/resets_at |
| `api/gateway_routes.py` | **新增**：`GET /api/v1/gateway/providers`（密钥打码、熔断状态、命中规则），`write:tools` 权限 |
| `core/errors.py` | 新增 `QUOTA_EXCEEDED` 已有、`MODEL_UNAVAILABLE`(503) |
| `frontend/src/features/usage/` | 配额进度条 + provider 维度列 |

## 7. 分期与验收

| 期 | 内容 | 验收 |
|---|---|---|
| **P0** 路由（约 0.5d） | registry + 规则匹配 + `runs.provider_id` + 兼容垫片 | 配置为空时全部现有测试通过；配两条规则后 `gpt-4o*` 与 `qwen*` 打到不同上游（MockTransport 断言 URL） |
| **P1** 韧性（约 1d） | 重试边界、截止时间、熔断、`model_unavailable` | 首 token 前 500 → 重试成功且客户端只看到一份文本；首 token 后出错 → 不再发请求；熔断打开后走 fallback |
| **P2** 配额（约 2d） | 3 张表 + `reserve/settle/release` + 各调用方接入 + 迁移 | 并发测试只有 `limit` 个请求通过；无 usage 时按预留结算；过期预留被回收；子代理/定时任务/记忆提炼都被计数 |
| **P3** 观测（约 1d） | 配额/上游只读接口、`provider` 维度、前端配额条 | 报表能按上游拆 token；超限时 UI 显示重置时间 |
| **P4**（可选） | 入站 `/v1/chat/completions` 兼容层、价格表与金额、Redis 版熔断/配额 | 单独决策，见 §9 |

## 8. 测试计划

单元（`httpx.MockTransport`，不需要真上游）：

- 规则：精确 > 前缀 > `*`；未知模型落兜底；非法 `provider` 启动即失败；
- 重试：首 token 前失败重试一次；首 token 后失败**不**重试（断言只发一次请求）；429 带 `Retry-After` 时退避不超过 5s；
- 熔断：连续失败达到阈值打开；冷却后半开只放一个请求；全开返回 503；
- 配额：`limit=10`、并发 20 个 `reserve(est=1)` 恰好 10 个成功（`BEGIN IMMEDIATE` 下用线程跑）；`settle(actual < reserved)` 释放差额；`usage=None` 时按 `reserved` 记账；
- 兼容：`MODEL_PROVIDERS` 为空 + 旧 `MODEL_PROVIDER=ollama` → 行为与今天逐字节一致（复用 `test_ollama_provider.py` 的断言）。

集成：

- HITL 挂起 → 批准 → 续跑：同一个 `run_id` 只产生一条 `reservation`；
- 客户端断流（`GeneratorExit`）：预留被 `release` 或按首 token 状态结算，不泄漏；
- 子代理 + 定时任务 + 记忆提炼：`quota_ledger.consumed_tokens` 三者都被累加（今天都是 0）。

## 9. 风险与不做什么

**风险**

- **首 token 后不可重试**是硬约束，不是偷懒。想在"更早"建立重试能力，就得让上游支持幂等重放，不在本次范围。
- **SQLite 写竞争**：配额 UPDATE 是写事务，高并发会撞 `database is locked`。缓解：短事务 + 重试（沿用现有 session 策略），并在文档里写明上限；生产多副本应换 PG（`DATABASE_URL` 已支持）。
- **多进程配额不精确**：SQLite 下"恰好 limit"只在单写者模型下成立；多 worker 时是"接近"，需要在 README 里说明而不是假装精确。
- **`provider_id` 与 `model` 双写**：换路由后历史 `runs` 的 `provider_id` 为空，报表要能显示"未知上游"，不能当成一个假 provider 计入分解。
- **预估偏差**：`chars/3.2` 对中文偏乐观、对代码偏保守；这是准入门槛，不影响结算与报表。要不要按模型配 tokenizer 留给 P4。

**不做什么**（明确防止范围膨胀）

1. **不做 OpenAI 兼容的入站代理**（把平台当 `/v1` 网关给外部客户端用）。那是另一套鉴权与计费模型，与"平台内 Agent 调用模型"是不同产品；要做单独立项。
2. **不做语义缓存**：命中率低、失效语义复杂，收益远小于上面三件事。
3. **不做 prompt 防火墙 / 内容审核网关**：属于安全域，与配额/路由混在一起会让两层都不可测。
4. **不把密钥搬进数据库**：与 MCP 的既有立场一致；没有 `write:*` 能写凭据的 API。
5. **不做金额**：等价格表（`docs/features/README.md` 的 B5 待办）；token 口径是它的前置，先把口径做准。
6. **不做精确 tokenizer**：引入 tiktoken 会绑死模型系列，且与"预估只用于准入"的设计不符。

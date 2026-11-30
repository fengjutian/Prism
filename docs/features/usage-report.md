# 用量报表

> 对标：Octop 的 `api/common/usage_xlsx.py` + `api/routers/usage`（用量统计 / 导出 xlsx）
> 状态：**已实现（运行次数、字符数与 token 口径；不含金额）**

## 1. 要解决什么

平台跑起来之后，"最近谁在用、用得多不多、哪个 Agent 最费"这些问题只能靠翻
运行记录表去数。Octop 有用量统计与 xlsx 导出，本项目补上同一层能力：
把运行与工具调用聚合成能直接看的报表。

## 2. 口径是什么（以及不是什么）

统计的是**运行次数、字符数与 token**：

| 指标 | 来源 | 含义 |
|---|---|---|
| 运行次数 / 成功 / 失败 | `runs` 表 | 窗口内落库的运行记录 |
| 工具调用 | `runs.tool_calls` 或 `tool_invocations` | 按维度取其一，见下 |
| 输入 / 输出字符 | `runs.prompt_chars` / `answer_chars` | 上下文规模，不是计量单位 |
| 输入 / 输出 token | `runs.prompt_tokens` / `completion_tokens` | 模型**上报**的 token 数 |
| 平均耗时 | `finished_at - started_at` | 只统计有结束时间的运行 |

### 2.1 token 口径的三条规则

**规则一：模型没上报就是缺数据，不是 0。**

`runs.prompt_tokens` 与 `runs.completion_tokens` 是**可空**的，`NULL` 表示
"模型没有上报"。写成 0 会被报表当成"真的没消耗"，那是两件完全不同的事。

因此 Mock provider 也不上报——它背后没有真实模型调用，编一个数字出来
只会让报表看起来有数据、实际是假的。

**规则二：工具循环里多次模型调用的 token 要累加。**

一次运行里模型可能被调用多次（每轮工具调用后都要再问一次模型）。
每次都是一次真实计量，所以按运行累加，**不是**只取最后一次——
只取最后一次会把中间的消耗抹掉。

**规则三：合计旁边必须给出覆盖范围。**

`runs_with_usage` 是上报了 token 的运行数，`usage_coverage` 是它占全部运行的比例。
覆盖不满 100% 时，token 合计是**下界**。只给一个合计数而不给覆盖范围，
用户会把"部分运行没上报"误读成"消耗就这么少"。

### 2.2 usage 是怎么被采到的

**OpenAI 兼容**：流式接口默认**不**返回 usage，必须显式要：

```json
{"stream_options": {"include_usage": true}}
```

有个坑：usage 位于**最后一个** chunk，而那个 chunk 的 `choices` 是**空数组**。
读取必须放在 `if not choices: continue` **之前**，放在后面就正好被丢掉
（`backend/app/services/model_gateway.py`，`_consume_sse`）。

个别兼容服务不认 `stream_options` 会直接 400。平台会自动**去掉它重试一次**：
拒绝时错误文案未必点名该字段（有的只回一句 "invalid request"），
窄匹配会让这类服务直接不可用，而多一次往返的代价可以忽略。
要彻底不发送该字段，设 `MODEL_STREAM_INCLUDE_USAGE=false`。

**Ollama**：token 计数在最后一个 NDJSON 帧里（`prompt_eval_count` /
`eval_count`），常与 `done: true` 同帧。

**不猜**：拿字符数除以 4 去"估算" token 数是最省事的做法，但估算值混进汇总，
会让基于它做的成本决策全部失真。宁可留空。

## 3. 为什么在 Python 里聚合

时间分桶在 SQLite 与 PostgreSQL 上用的函数不同（`date` / `date_trunc`），
时区处理也不同。放进 Python 聚合，两端行为一致，也才做得成
「没有数据的那天也要出现在折线图上」这种展示逻辑（`_bucket_keys`，
`backend/app/services/usage.py:87`）。

代价是窗口内的运行要取出来在内存里算，因此窗口上限 `MAX_DAYS = 366`
（`backend/app/services/usage.py:30`），且只取需要的几列，不加载整行实体。

## 4. 三个维度

- `agent`：按 Agent 分解，key 是 Agent id，label 是 Agent 名称；
- `model`：按模型分解（`runs.model`）；
- `tool`：按工具分解（`tool_invocations.tool_name`）。

**各维度的字段含义不完全一样**，这是有意的：

- `agent` / `model`：运行数与字符数都来自运行记录，工具调用取运行上累计的值；
- `tool`：「运行」是**用过该工具的运行数**（按 run_id 去重），「工具调用」是
  **该工具的调用次数**，字符数不适用（工具调用本身不产生 prompt/answer）。

另外，总量的工具调用数与按工具分解求和可能差几条：两者的时间过滤条件不同
（运行按开始时间、调用按调用时间），跨窗口边界的运行会落到不同的桶里。

## 5. 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/usage/overview?days=30` | 总量指标 + 活跃维度数 + 日配额 |
| GET | `/usage/timeline?days=30&bucket=day` | 时间桶序列，空桶补零 |
| GET | `/usage/breakdown?days=30&dimension=agent` | 维度分解，按用量降序 |

`bucket` 取 `day` / `week` / `month`，`dimension` 取 `agent` / `model` / `tool`，
非法值返回 422。`days` 取值 1..366。

三个接口都带 token 相关字段：`prompt_tokens`、`completion_tokens`、
`runs_with_usage`、`usage_coverage`。`/usage/breakdown?dimension=tool` 的
token 不适用（工具调用本身不产生 prompt/answer），会显示为 `—`。

## 6. 前端

「用量」视图（侧栏第 9 项）：左边选时间范围 / 粒度 / 维度，右边是指标卡、
时间序列条形图与分解表。

条形图用原生 `<progress>` 画，不引图表库；时间序列按时间正序，
默认把图表滚到底部，否则「有数据的那天」在折叠线以下看不见。

token 的展示带**覆盖范围**：指标卡旁写明「token 由 N/M 次运行上报」，
覆盖不满时补一句"未上报的部分不计入，合计是下界"；分解表的 token 列在
没有任何上报时显示 `—` 而不是 0。

## 7. 实现位置

| 关注点 | 位置 |
|---|---|
| usage 捕获（OpenAI 兼容） | `backend/app/services/model_gateway.py`（`_consume_sse`、`_usage_fields`） |
| usage 捕获（Ollama） | `backend/app/services/ollama_provider.py` |
| 运行时累加 | `backend/app/services/agent_runtime.py`（`_LoopUsage`、`_run_loop`） |
| 落库 | `backend/app/models/entities.py`（`Run.prompt_tokens` / `completion_tokens`） |
| 聚合逻辑 | `backend/app/services/usage.py` |
| 接口 | `backend/app/api/usage_routes.py` |
| DTO | `backend/app/schemas/dto.py`（`UsageOverviewRead` 等） |
| 前端 | `frontend/src/panels.tsx` `UsagePanel`、`frontend/src/App.tsx` 的「用量」视图 |

## 8. 测试

- 总量：运行/成功/失败/错误/工具调用/字符数/平均耗时；
- 活跃维度数：Agent 数、模型数、工具数；
- 窗口过滤：窗口外的运行不计入；
- 时间序列：空桶补零、按月分桶、非法 `bucket` 422；
- 维度分解：Agent 用名称而非 id、模型与工具各自的口径、非法 `dimension` 422；
- 边界与隔离：`days` 越界 422、跨租户不可见、viewer 角色可读；
- **token 采集**：usage 在 choices 为空的最后一个 chunk 里也能被抓到
  （回归用例钉住读取位置）；没上报时是 `None` 而不是 0；整包 JSON 路径也拿得到；
  服务端 400 时自动退回不带 `stream_options` 重试；关掉开关后不重试也不发送；
- **token 累加**：工具循环里两次模型调用的 token 累加，不是只取最后一次；
- **覆盖范围**：一次上报 + 一次没上报时 `usage_coverage` 是 0.5，
  合计只含上报的那次。

## 9. 明确不做

- 不做金额与单价换算（没有模型价格表；token 数是它的前置，已经有了）；
- 不做实时推送（报表是打开时算的，不是订阅式的）；
- 不做跨租户汇总（报表只看本租户）；
- 不做 token 估算（模型没上报就留空，不拿字符数去猜）。

xlsx 导出另见 [用量报表 xlsx 导出](usage-xlsx-export.md)——它复用本文的聚合，
口径与屏幕一致。

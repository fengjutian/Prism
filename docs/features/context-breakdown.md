# 上下文占用分解

> 对标：Octop 的 `infra/agents/threads/context_breakdown.py`
> 状态：**已实现**

## 1. 问题：预算被谁吃掉了，说不清

`context_max_chars`（默认 24000）给历史装载设了一条线。超出的旧消息整条丢弃，
用户会感到"Agent 失忆"——[context-summary.md](context-summary.md) 里的摘要压缩
缓解了这件事。

但预算本身有个更基础的问题：**它只约束初始装载，工具循环完全在它之外**。

一次运行的实际流程是：

1. 装载历史 → 按预算裁剪 → 发出第一次请求；
2. 模型请求工具 → 工具结果**追加**进消息列表；
3. 带着追加后的消息再发一次请求 → 如此往复。

第 2 步追加的 assistant 工具调用消息和 tool 结果消息，**从来不会被预算检查**。
`context_max_chars` 只在 `build_messages` 里用过一次，工具循环里再没有第二次。

结果就是：实际发给模型的请求可以超出声明的预算，而且**超出多少没有硬上限**：

- 成功的结果在上下文里最多贡献约 4000 字符（`tool_result_offload_chars`，
  超过这个数会被旁路成信封，见 [tool-result-offload.md](tool-result-offload.md)）；
- 但 `max_tool_iterations`（默认 4）限制的是**轮数**，不是**工具调用数**——
  模型一轮里可以请求多个工具，每个都会追加一条消息；
- **失败的结果根本不旁路**（`should_offload` 只处理 `succeeded`），
  它的错误信息会整段进上下文。

所以"预算 24000"这句话，在工具循环里并不成立。

而这一切在系统里完全不可见。`runs` 表记的是 `prompt_chars`（最终 prompt 的总长度），
但那是**事后**的一个总数，不告诉你"哪一块吃掉的"。

## 2. 根因：两个盲区

**盲区一：工具结果不在预算里，也不在任何视图里。**

预算的语义是"单次请求能带多少历史"。工具结果不是历史，是本次运行新产生的内容，
所以它从设计上就绕开了预算——这本身不算错，问题是**没人知道它绕开了多少**。

**盲区二：工具定义根本不在消息里。**

`state.tool_specs` 每次请求都随 body 发给模型，占的是模型的输入窗口，
但它既不在 `state.messages` 里，也不在预算里。MCP 工具一多（每个都带完整 JSON Schema），
这一块可以相当可观——它完全是个黑洞。

**共同点：缺的不是"更多数字"，而是"同一口径下的分解"。**

一个孤零零的总数（`prompt_chars`）回答不了"该优化什么"。要能回答，得满足：

- 各分项之和等于总数（否则数字之间对不上，等于没测）；
- 总数与预算**同口径**（否则"超没超预算"是个假问题）；
- 每一轮请求都量一次（否则看不到工具循环里的增长）。

## 3. 方案：纯函数算分解，挂在运行事件上

### 3.1 分解口径

`backend/app/services/context.py:28` 的 `ContextBreakdown` 是冻结 dataclass：

| 字段 | 含义 |
|---|---|
| `budget_chars` | 声明的预算（`context_max_chars`） |
| `used_chars` | 消息部分实测占用（**与 `build_messages` 同口径**，可直接与预算比） |
| `system_chars` | system 消息实测字符数 |
| `agent_prompt_chars` / `skills_chars` / `mode_hint_chars` / `memory_chars` / `summary_chars` | system 的五个来源 |
| `history_chars` | 保留下来的对话历史 |
| `tool_result_chars` | **工具循环里累积的工具结果**（预算管不到的那块） |
| `overhead_chars` | 每条非 system 消息的固定结构开销估算 |
| `tool_spec_chars` | **工具定义**（预算外的另一块） |
| `kept_messages` / `dropped_messages` / `truncated_newest` | 装载结果 |
| `system_parts_known` | system 构成是否可还原（见 §5） |

两个派生量：`over_budget`（`used_chars > budget_chars`）、`request_chars`
（`used_chars + tool_spec_chars`，即一次请求真正带走的字符数）。

### 3.2 口径必须与 `build_messages` 一致

这是整个设计里最容易被做错的一步。

`build_messages` 的预算算法（`context.py:218`）是：先扣掉整个 system 提示，
然后**给每条历史消息算 8 字符开销**——但 system 那条自己没被算钱。

所以分解里的开销必须同样只算非 system 消息（`context.py:145` 的 `measure_overhead`），
否则初始装载完的上下文会比预算多 8 字符，"超没超预算"就永远是个说不清的问题。

这条不变量被测试钉住了：

> **刚装载完的上下文，分解的 `used_chars` 必须精确等于 `build_messages` 的
> `used_chars`，且 `over_budget` 必为 False。**

（`backend/tests/test_context_breakdown.py` 的 `test_loaded_context_never_exceeds_budget`）

### 3.3 两个纯函数

- `measure_messages(messages)`（`context.py:111`）——按角色把消息量一遍，
  返回 (system, history, tool)。
  工具循环里追加的 assistant 工具调用消息 `content` 通常是空的，
  只量 `content` 会把它们当成零成本消息，所以 `tool_calls` 的参数文本也计入。
- `measure_tool_specs(specs)`（`context.py:157`）——工具定义的 JSON 序列化长度。

`build_breakdown(...)`（`context.py:169`）把它们合成一个 `ContextBreakdown`。
纯函数，不碰数据库、不构造运行时状态——要测就单独测。

### 3.4 挂在运行事件上

分解数据放在 `run_events` 里，不新增表、不新增接口：

- `run.started`——装载完上下文时的分解（`agent_runtime.py:506`）；
- `model.request`——**每一次**请求前的分解（`agent_runtime.py:255` 流式、
  `agent_runtime.py:584` 非流式）。

`model.request` 每轮一条，所以事件流本身就是一条占用增长曲线。

同时写进 OTel span（`agent_runtime.py:590` 附近）：
`context.used_chars` / `context.over_budget` / `context.tool_result_chars` /
`context.tool_spec_chars`。

### 3.5 前端

`frontend/src/panels.tsx` 的运行面板直接消费运行事件：取最后一条带 `context`
的事件渲染成分解卡片（系统提示及其分项 / 对话历史 / 工具结果 / 结构开销 /
消息合计 / 工具定义），超预算时高亮。没有新增接口。

## 4. 边界：这套数字能回答什么，不能回答什么

**能回答**：

- 这次请求里，哪一块占了多少字符；
- 工具循环把请求撑大了多少（第 1 轮 vs 第 N 轮的 `tool_result_chars` 差值）；
- 请求是否已经超出声明的预算；
- 工具定义占了多少——这块以前完全看不见。

**不能回答**：

- **不是 token 数**。字符只是保守近似，和 token 没有固定换算关系。
  要看真实计量，用[用量报表](usage-report.md)里的 token 口径（那也是模型的真实上报）。
- **不保证每条消息的 token 数**。开销是估算（每条 8 字符），
  分项之和是精确的字符数，加起来是估算值。
- **不改变裁剪行为**。分解是**观测**，不是**控制**：工具结果超预算时，
  本版本依然会把它们原样发给模型（见 §6）。

## 5. 一个刻意的处理：续跑时承认「不知道」

从检查点续跑（HITL 批准后）时，system 提示是**当初**拼装的那一条，
我们没有它的拼装过程——`agent.skills`、`mode`、`memory`、`summary` 各自占多少，
无法还原。

此时 `context_parts` 为空，`system_parts_known` 为 `False`，
五个分项留 0，但 `system_chars` 仍然照实量出来。

**不编造**：把整个 system 记成"Agent 提示"是一种看起来完整、实际是假的数据。
宁可标"不可还原"，也不要给一个错的分项。

## 6. 明确不做

- **不做超预算裁剪**。工具结果超预算后自动丢弃是另一个决定，
  而且有个硬约束：不能只丢 tool 结果而留下对应的 assistant tool_call 消息
  （很多 provider 会因 tool 消息缺 tool_call 直接报错），必须成对丢弃。
  这件事单独做，不和观测混在一起。
- **不做 token 换算**。不拿字符数除以 4 冒充 token——那是猜，不是计量。
- **不做按模型的 tokenizer 精确计数**。会引入与具体模型绑定的依赖，
  跨 provider 不可控；字符口径和真实 token 上报两条线分开走。
- **不做"上下文健康度"评分**。综合评分会把差异掩盖成一个数字，
  反而不如分项直观。
- **不新增接口**。分解挂在已有的运行事件里，不为它开新端点。

## 7. 实现位置

| 关注点 | 位置 |
|---|---|
| 分解数据结构与纯函数 | `backend/app/services/context.py` `ContextBreakdown` / `measure_*` / `build_breakdown` |
| 运行时采集与事件投递 | `backend/app/services/agent_runtime.py` `_context_breakdown`、`_start`、`_run_loop`、`_respond_stream` |
| 续跑时标记「不可还原」 | `backend/app/services/agent_runtime.py` `_resume_state` |
| 前端卡片 | `frontend/src/panels.tsx` `ContextBreakdownCard` |
| 测试 | `backend/tests/test_context_breakdown.py` |

## 8. 测试

- 纯函数：按角色拆分、工具调用参数计入、开销口径与 `build_messages` 对齐、
  分项之和等于总数、超预算判定、构成不可还原时的标记；
- 不变量：初始装载后 `used_chars` 精确等于 `build_messages` 的口径且不超预算；
- 运行时：`run.started` 与每次 `model.request` 都带分解；
- 工具循环：第 2 轮的 `tool_result_chars` 变大、请求因此超出预算；
- 续跑：`system_parts_known` 为 False，system 总量仍照实量出。

负例已验证：改错开销口径、漏掉工具结果计量、假装知道续跑时的构成——
三种改坏都会让对应用例变红。

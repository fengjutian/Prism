# 上下文超预算裁剪

> 对标：Octop 的 `infra/agents/threads/context_breakdown.py` + harness 的 context trim
> 状态：**已实现**
> 目标版本：V0.3

## 1. 要解决什么

`CONTEXT_MAX_CHARS`（默认 64000）只管**初始装载**：历史装不下时按预算装，装不下的旧消息丢掉。

但工具循环里新产生的消息**从来不受这个预算约束**：

- 模型每轮都会收到上一轮的全部工具结果；
- 工具结果往往比用户输入大一个量级（一次爬取、一份报表、一次 grep）；
- 循环最多跑 `MAX_TOOL_ITERATIONS` 轮（默认 24），每轮都往上叠。

结果就是：第 1 轮请求 8 KB，第 3 轮就可能变成 200 KB——直接撞模型窗口，
provider 返回 400，而用户看到的只是一句「模型调用失败」。更糟的是这类失败
**无法复现**：同样的对话，下一次可能就不超了。

另外，工具定义（JSON Schema）根本不在消息里，但每次请求都随 body 发给模型——
它占的是模型的输入窗口，却从来不受字符预算约束。不量出来就看不见。

## 2. 根因

预算只在**装载**那一刻生效，之后没有任何闸门。系统默认「模型请求不会超预算」，
但工具循环打破了这个假设，而没有任何机制发现它。

## 3. 方案

两件事：

**① 请求前把上下文裁回预算内。** 每次调用模型前先量一次，超了就裁：

```
backend/app/services/conversations/context.py:414   trim_to_budget(messages, budget_chars=...)
backend/app/services/agents/runtime/agent_runtime.py:557   AgentRuntime._trim_context(state)
```

裁剪的阶梯是「从损失最小到损失最大」：

1. **整组丢弃最旧的工具调用组**——模型早就用完那些结果了；最后一组永远不整组丢
   （那是它刚调的工具，它要知道结果）；
2. **让最旧的历史消息给工具结果让位**——system 与当前这次输入永远保留；
3. **把工具结果的内容压成占位**（保留 `tool_call_id` / `name` 结构，只丢 payload），
   最新的那条不动。

裁到底仍然超预算时，如实上报 `still_over_budget=true`，**不假装压进去了**。

**② assistant 的工具调用消息与它的 tool 结果成对处理。** 这是唯一的硬约束：
拆开会让 provider 直接拒（tool 消息缺 tool_call，或 tool_call 没有结果）。
所以裁剪的最小单位是「一组」，不是一条消息。

裁剪之后，把这次请求的占用分解记进事件（`context` 字段），让「为什么变小了」可见：

```
backend/app/services/conversations/context.py:204   build_breakdown(...)
backend/app/services/agents/runtime/agent_runtime.py:541   AgentRuntime._context_breakdown(state)
```

## 4. 边界

- **裁剪是不可逆的**：被丢弃的消息不会回来。被压成占位的结果也长不回去。
  所以只在**确实超预算**时才动刀，不做「预防性瘦身」。
- **成对处理**：宁可少裁，也不能产出 `tool_calls` 与 tool 结果数量不等的序列。
- **system 与当前这次输入不裁**：裁掉当前输入等于没回答这次问题。
- **工具定义不裁**：工具定义裁了就等于让模型看不见某个工具，
  那是策略问题（policy engine 的活），不是预算问题。
- **字符口径，不是 token 口径**：与 `build_messages` 保持同一口径，
  避免引入与具体模型绑定的 tokenizer。

## 5. 配置

| 配置 | 默认 | 作用 |
|---|---|---|
| `CONTEXT_MAX_CHARS` | 64000 | 请求的字符预算 |
| `CONTEXT_TOOL_LOOP_TRIM_ENABLED` | `true` | 关掉则保持旧行为（可能超预算） |

## 6. 实现位置

| 关注点 | 位置 |
|---|---|
| 裁剪算法与成对分组 | `backend/app/services/conversations/context.py` `trim_to_budget` |
| 预算口径的占用量 | `backend/app/services/conversations/context.py` `measure_used_chars` |
| 占用分解 | `backend/app/services/conversations/context.py` `build_breakdown` |
| 请求前接入（流式与非流式各一处） | `backend/app/services/agents/runtime/agent_runtime.py` `_trim_context` |
| 事件 | `context.trimmed`，`stage="tool_loop"` |

## 7. 测试

`backend/tests/conversations/test_context_trim.py`：

- 成对处理：裁剪后 assistant 的 tool_calls 与 tool 结果数量仍然相等；
- 裁剪阶梯：先丢整组工具调用组，再丢历史消息，最后才压占位；
- system 与当前输入永远保留；
- 裁到底仍超预算时 `still_over_budget` 为真；
- 关闭开关后保持旧行为。

`backend/tests/conversations/test_context_breakdown.py`：

- 分解口径与 `build_messages` 一致（刚装载完必然不超预算）；
- `run.started` / `model.request` 事件带分解；
- 续跑时 system 构成不可还原（`system_parts_known=false`）。

## 8. 明确不做

- **不做 token 精确计数**：仍是字符预算（换 tokenizer 会与具体模型绑定）。
- **不做摘要式裁剪**：历史被丢就是被丢，摘要只由 `CONTEXT_SUMMARY_*` 那条路负责。
- **不做「按重要性裁剪」**：判断哪条消息更重要需要模型参与，
  那是一次额外的模型调用，成本与延迟都不可控。
- **不裁工具定义**：那是策略问题。
- **不做跨请求的上下文持久化裁剪**：裁剪只作用于本次运行的消息序列。

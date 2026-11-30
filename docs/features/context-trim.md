# 上下文超预算裁剪

> 对标：Octop 的 harness compaction（`infra/agents/memory/slim*.py`）的裁剪侧
> 状态：**已实现**

配套：[上下文占用分解](context-breakdown.md)（把占用量出来）、
[工具结果大 payload 旁路](tool-result-offload.md)（把单个大结果挪出上下文）。

## 1. 问题：预算管不住的那部分

`context_max_chars`（默认 24000）约束的是**初始历史装载**。工具循环里追加的
assistant 工具调用消息与 tool 结果消息，从头到尾没有任何预算检查。

所以一次运行实际发出去的请求可能是这样：

```
[system] + [历史] + [assistant(工具调用)] + [工具结果] + [assistant(工具调用)] + [工具结果] ...
```

`[工具结果]` 是本次运行**新产生**的，不是历史，预算看不见它。累积起来能远超预算。

更麻烦的是几个放大因素：

- `max_tool_iterations`（默认 4）限的是**轮数**，不是**工具调用数**——
  模型一轮里可以请求多个工具，所以工具结果的条数**没有硬上限**；
- 成功的结果超过 `tool_result_offload_chars`（默认 4000）会被旁路，
  但**失败的结果根本不旁路**（`should_offload` 只处理 `succeeded`），
  它的错误信息会整段进上下文。

结果是：请求可能撞上模型窗口上限被 provider 拒（400），或者静悄悄地多花几倍的钱。

[上下文占用分解](context-breakdown.md)把这件事量了出来。这一件是**补那道闸**。

## 2. 根因：消息序列有合法性约束，不能随便丢

这不是"超了就截断"那么简单。OpenAI 兼容协议对消息序列有硬要求：

> assistant 声明了 N 个 `tool_calls`，就必须有 N 个对应的 tool 消息跟着，
> 且 `tool_call_id` 要对得上。

拆开的后果：

- tool 消息找不到对应的 tool_call → provider 直接报 400；
- tool_call 找不到对应的结果 → provider 报"工具调用未完成"。

所以**只丢 tool 结果、留下 assistant 的 tool_call 消息**这种最直觉的做法，
恰恰是唯一不能做的做法。

另外两条不能碰的：

- **system 消息**永远保留；
- **最后一条 user 消息**永远保留——那是当前这次输入，丢了等于没回答。

## 3. 方案：按阶梯裁，组为单位

`backend/app/services/context.py:276` 的 `trim_to_budget` 是一个纯函数：
输入消息列表，输出裁剪后的**新列表**（不改调用方的原列表）+ 一份结果说明。

### 3.1 先认组

`_tool_groups`（`context.py:212`）把消息扫一遍，找出
「assistant(tool_calls) + 其后紧跟的 tool 消息」这些**组**。

组是裁剪的最小单位——要么整组留，要么整组走。这条约束从数据结构上就保证了
"不会拆散"。

### 3.2 裁剪阶梯（损失从小到大）

| 步骤 | 动作 | 为什么 |
|---|---|---|
| ① | **整组丢弃最旧的工具调用组** | 模型早就用完那些结果了；组为单位，不会拆散 |
| ② | **让最旧的历史消息给工具结果让位** | 历史本来就是按预算裁的，让位是同一件事 |
| ③ | **把工具结果的内容压成占位** | 保留结构（`tool_call_id` / `status`），只丢 payload |

每一步做完都重新算一次占用，够小就停。

**最后一组永远不整组丢**：那是模型刚调用的工具，它要知道结果。
**最新的那条工具结果内容也不动**——压成占位等于给模型留一个洞，
它多半会重试一次工具，白费一轮。

### 3.3 压不下的三种情况

诚实地说做不到，而不是假装做到了：

- **历史让完了还是超** → 继续压工具结果内容；
- **压完了还是超** → 返回 `still_over_budget=True`，记事件 + 记 warning 日志；
- **单个工具结果就装不下** → 这时能救它的是[旁路机制](tool-result-offload.md)
  （超过 4000 字符的结果会被挪进产物中心），不是裁剪。

### 3.4 挂载点

`agent_runtime.py:568` 的 `_trim_context` 在**每次模型请求前**调用：

```
请求前 → 裁剪 → 记 context.trimmed 事件 → 量分解 → 发出去
```

裁剪结果**就地替换** `state.messages`（`state.messages[:] = outcome.messages`）。
这一点很重要：HITL 挂起时保存的检查点引用的就是同一个列表，
所以续跑时拿到的是**裁剪后的合法序列**，不是"裁之前那份"。

### 3.5 事件

裁剪发生时记一条 `context.trimmed`，`stage="tool_loop"`：

```json
{
  "stage": "tool_loop",
  "dropped_tool_groups": 1,
  "truncated_tool_results": 0,
  "dropped_history_messages": 0,
  "saved_chars": 1043,
  "used_chars": 1101,
  "max_chars": 24000,
  "still_over_budget": false
}
```

初始装载那条 `context.trimmed` 加了 `stage="history_load"` 区分开。

## 4. 边界

- **字符口径，不是 token**。跟分解一样：`context_max_chars` 是字符预算，
  它是模型 token 窗口的**保守代理**，不是窗口本身。超一点点通常无害，
  超很多才会被 provider 拒。所以裁剪是安全阀，不是硬闸。
- **工具定义不计入预算，也裁不掉**。它不在消息里，删了模型就调不了工具。
  要治它得限制暴露给模型的工具数量，那是另一件事。
- **裁剪不可逆**。被丢弃的消息不会回来；被压成占位的结果也不会自己长回去。
  所以只在真的超预算时才动刀。
- **不重排消息**。裁剪只做删除与替换，不改变顺序，不合并消息。

## 5. 明确不做

- **不裁工具定义**。删了工具模型就调不了，那是功能性破坏，不是优化。
- **不做摘要式的工具结果压缩**。压成占位只是标记"这里有东西但没给你"，
  不是把内容摘要化——摘要要额外一次模型调用，成本与复杂度都另算。
- **不改预算的语义**。`context_max_chars` 一直是"单次请求的消息字符数"，
  这一件只是把它从"只管初始装载"补齐成"管每次请求"。
  **不把它改成 token 口径**（那是另一件事，见
  [用量报表](usage-report.md)的真实计量）。
- **不做请求重试**。裁完超预算就如实报，不自动重试、不自动降级。

## 6. 实现位置

| 关注点 | 位置 |
|---|---|
| 裁剪纯函数与结果结构 | `backend/app/services/context.py` `trim_to_budget` / `TrimOutcome` |
| 分组与历史定位 | `backend/app/services/context.py` `_tool_groups` / `_oldest_droppable_history_index` |
| 运行时挂载与事件 | `backend/app/services/agent_runtime.py` `_trim_context` |
| 开关 | `backend/app/core/config.py` `CONTEXT_TOOL_LOOP_TRIM_ENABLED`（默认开） |
| 前端 | `frontend/src/panels.tsx` 分解卡片里的「本次运行裁剪过」一行 |
| 测试 | `backend/tests/test_context_trim.py` |

## 7. 测试

- **纯函数**：预算内不动手；超预算整组丢最旧的；最后一组不整组丢；
  当前输入不丢；历史让位；工具结果内容压占位（保留 status 与 tool_call_id）；
  压不下时如实报；不改调用方的列表；裁剪口径与分解口径一致。
- **不变量**：各种消息形状 × 各档预算下，裁完的序列**必须合法**
  （每个 tool_calls 后面紧跟同样数量、id 对得上的 tool 结果）。
- **运行时**：超预算时记 `context.trimmed`（stage=tool_loop）；裁完的请求
  不再超预算；旧的那组真的没发出去；开关关掉就一条都不裁。

负例已验证：把整组丢弃改成只丢 tool 结果（拆散一组）→ 不变量用例报
"工具调用与结果不成对"；把"最后一组不丢"改成"最后一组也丢"→ 多条用例变红。

> 顺带修掉一个真 bug：负例过程中发现，当一组没有 tool 结果时（畸形输入），
> 删除是空操作，裁剪循环会**空转不退出**。现在只处理"真的带着 tool 结果"的组，
> 并且每轮都检查是否真的删掉了东西。

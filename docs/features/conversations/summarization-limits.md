# 摘要输入上限与上下文溢出降级

> 对标：octop-harness 1.0.14 的 `middleware/summarization_limits.py`（242 行）。
> 状态：**🚧 P0 已实现（默认关闭）** —— 开关 `CONTEXT_SUMMARY_LIMITS_ENABLED`；
> 目标版本 V1.4
> 关联：[context-summary.md](context-summary.md)（摘要替代丢弃）、
> [context-trim.md](context-trim.md)（超预算裁剪）、
> [../models/ai-gateway.md](../models/ai-gateway.md)（错误码与配额）

## 1. 问题

摘要本身是一次模型调用。**输入**是「已经装不下的那段历史」——它恰恰可能是全对话里最长的一段。
因此存在一条很容易踩到的路径：

> 历史越长 → 越需要摘要 → 摘要请求本身越大 → 模型直接报 `context_length_exceeded` → 摘要失败 →
> 退回整条丢弃 → 用户感觉 Agent 突然失忆。

现在的兜底是 `except Exception: return conversation.summary`：不报错、不降级、也不告诉用户
发生了什么。

## 2. 现状（已核实）

| 事实 | 位置 |
|---|---|
| 触发条件：历史 + system prompt 超过 `context_max_chars × 0.8` | `agent_runtime.py` `_ensure_summary`（`context_summary_trigger_ratio`，默认 0.8） |
| 每次最多压到「保留最近 6 条」之前 | `context_summary_keep_messages = 6` |
| 输出上限 2000 字符 | `context_summary_max_chars = 2000` |
| **输入只按字符截断**：`max_chars × 6 = 12,000` 字符 | `services/conversations/summarizer.py` |
| 任何异常都退回旧摘要（= 整条丢弃） | `agent_runtime.py` `_ensure_summary` 的 `except Exception` |
| 网关只暴露 HTTP 状态码，不解析厂商错误体 | `services/model_providers/model_gateway.py`（`MODEL_PROVIDER_ERROR` + `provider_status`） |
| 已有 token 估算器 | `services/usage_reporting/quota.py:128` `estimate_input_tokens()` |

## 3. 根因

两件事：

1. **口径错位**：触发用字符（`context_max_chars`）、模型窗口是 token。12,000 字符对中文约
   5–6k token，对代码/英文约 3k token——同一段文本在不同内容下差一倍，字符口径无法保证不超窗。
2. **错误不分类型**：`except Exception` 把「限流」「网络」「上下文超窗」当成同一件事。
   超窗是**可以降级重试**的，限流是**不该动状态**的。

## 4. 方案

### 4.1 两档 token 上限

```text
SUMMARY_INPUT_TOKEN_LIMIT        = 8000   # 正常摘要请求的输入上限
SUMMARY_INPUT_RETRY_TOKEN_LIMIT  = 4000   # 超窗后重试的上限
```

- 用 `estimate_input_tokens()`（chars/3.2）估，和配额口径一致，不引 tiktoken；
- 超限时**从最老的消息开始丢**（保留最近的），而不是截断一段字符串——截断会把一条消息切成半句，
  摘要模型容易编造。

### 4.2 识别「上下文溢出」

网关在 `provider_status == 400/413` 时读一次响应体，命中以下任一即归类为
`CONTEXT_OVERFLOW`（新错误码）：

- `context_length_exceeded`、`maximum context length`、`too many tokens`、`prompt is too long`；
- 命中后**不重试同一请求**（重试只会再失败一次），直接走 4.3 的降级。

其余错误（429 / 5xx / 网络）保持现状：记日志、返回旧摘要、不动 `summary_message_count`。

### 4.3 降级阶梯（只有超窗会往下走）

```text
① 正常：输入 ≤ 8000 token
   ↓ 超窗
② 重试：重建输入 ≤ 4000 token（丢更老的消息）
   ↓ 仍超窗
③ 占位摘要：写一段固定文案 + 标记已覆盖到「保留最近 20 条」之前
   ↓ 其它错误
④ 保持旧摘要（现状行为，不改状态）
```

占位摘要文案（中文，进 `conversation.summary`）：

> 更早的对话过长，无法压缩成摘要。请以最近的消息为准继续；不要重复已经完成的工具调用。

**关键点**：③ 会推进 `summary_message_count`，否则下一轮会拿同一段超长历史再试一次，
形成「每轮都失败一次模型调用」的循环。

### 4.4 观测（P0 已落地口径）

- 沿用结构化日志 `history summarized`，新增字段 `degraded`（空串 / `retry` / `placeholder`）；
  把它做成运行事件（`history.summarize_degraded`）放在 P1——`_ensure_summary` 现在拿不到 recorder。
- 运维页（用量报表）加一行「摘要降级次数」在 P1：它上升说明 `context_max_chars` 配得太大，
  或者摘要模型的窗口太小。

### 4.5 开关

`CONTEXT_SUMMARY_LIMITS_ENABLED` 默认 **false**；关闭时完全走现有路径。

## 5. 边界（明确不做）

- **不改触发比例与保留条数**（0.8 / 6 是产品决定，这次只动「摘要请求怎么发」）。
- **不做分层摘要 / 摘要的摘要**（一次摘要已经够贵）。
- **不换摘要模型**：仍然用 Agent 自己的模型（`agent.model`），保证配额与成本口径一致。
- **不对失败做无限重试**：最多一次降级重试。

## 6. 验收

- 关闭开关：摘要请求与现在逐字节相同；
- 构造 300 条长消息 → 正常路径输入 ≤ 8000 token；
- 用假 provider 返回 `400` + `{"error":{"code":"context_length_exceeded"}}`：
  第一次重试的输入 ≤ 4000 token，第二次仍超窗 → 写占位摘要且 `summary_message_count` 前进；
- 429：不降级、不改 summary、下一轮仍会正常尝试；
- 占位摘要后，下一轮**不再**对同一段历史发起摘要（断言模型调用次数）；
- 事件 `history.summarize_degraded` 只在 ② / ③ 出现。

## 7. 分期

| 期 | 内容 | 前置 | 状态 |
|---|---|---|---|
| P0 | token 两档 + 溢出识别 + 占位降级 + 日志字段 | 无 | ✅ 已实现（默认关） |
| P1 | 运行事件 `history.summarize_degraded`；运维页降级次数；`context_max_chars` 与模型窗口的一致性检查 | P0 | 📋 |

## 8. 实现位置

| 关注点 | 位置 |
|---|---|
| 溢出识别（不改错误码，只加 `details.context_overflow`） | `backend/app/services/model_providers/model_gateway.py` |
| 两档裁剪 + 降级阶梯 | `backend/app/services/conversations/summarizer.py`（`fit_history` / `summarize_with_limits`） |
| 占位摘要与覆盖范围推进 | `backend/app/services/agents/runtime/agent_runtime.py` `_ensure_summary` |
| 开关与阈值 | `backend/app/core/config.py`（`context_summary_*`） |
| 测试 | `backend/tests/conversations/test_summarization_limits.py`、`backend/tests/models/test_model_gateway.py` |

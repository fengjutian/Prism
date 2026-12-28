# 上下文占用分解接 token 口径

> 对标：Octop 的 `infra/agents/threads/context_breakdown.py`（只做到字符口径，本仓也是）
> 状态：**已实现（默认关闭）** —— 开关 `CONTEXT_TOKEN_BREAKDOWN_ENABLED`
> 目标版本：V0.4（半成品缺口补齐计划 W1 第 1 项，见 [gap-closing-plan.md](../planning/gap-closing-plan.md)）
> 关联：[context-breakdown.md](context-breakdown.md)（5 段字符口径）、[context-trim.md](context-trim.md)（超预算裁剪）

## 1. 问题

运行页的「上下文占用分解」只给字符数。字符对不上直觉：模型按 token 撞窗口、按 token 收费，
用户问「这次请求吃掉了多少上下文」，屏幕上回的是「12800 字符」——这和「多少 token」、
「离模型窗口还差多远」之间没有可直接换算的桥。

配额那边其实已经有 token 口径，但它**不能直接拿来当上下文占用**：

```
backend/app/services/usage_reporting/quota.py:149   estimate_tokens(messages)
```

它是「输入估算 + `MODEL_MAX_OUTPUT_TOKENS`」的**准入门槛上界**——输出那一截跟上下文占用
没关系。拿它当占用，会把数字说大。

## 2. 根因

三件事叠在一起：

1. **占用分解只有字符一套口径**：`build_breakdown` 的每个字段都是 `len()` 量出来的字符数，
   没有 token 侧的对照；
2. **估算器只有一个，而且语义不对**：`estimate_tokens` 服务于配额预留，
   缺一个「纯输入侧」的估算函数；
3. **前端没有类型也没有呈现**：`frontend/src/types.ts` 里根本没有 `ContextBreakdown` 接口，
   运行页只能把 payload 断言成 `Record<string,unknown>` 硬读，读到什么算什么。

另外还有一层口径陷阱：`model.request` 事件里有**两套**分解——
`payload.context`（预算口径，含每条消息的结构开销）与 `payload.context_breakdown`
（5 段字符口径，不含开销）。两套不能互相比较，token 侧必须落在同一套里，不能各挂一半。

## 3. 方案

### 3.1 拆出纯输入侧的估算器

```
backend/app/services/usage_reporting/quota.py:119   estimate_tokens_from_chars(chars)
backend/app/services/usage_reporting/quota.py:128   estimate_input_tokens(messages)
backend/app/services/usage_reporting/quota.py:149   estimate_tokens(messages)   # 语义不变
```

`estimate_input_tokens` 只数这次请求带进去的内容（纯文本与多模态片段里的 `text`），
不含输出上界。`estimate_tokens` 保持「输入估算 + `MODEL_MAX_OUTPUT_TOKENS`」不变——
它被网关与运行时用来做配额预留，改语义会动结算。

系数沿用配额那套 `CHARS_PER_TOKEN = 3.2`（`backend/app/services/usage_reporting/quota.py:78`），
两边能对上。

### 3.2 分解多出一整组 token 字段

```
backend/app/services/conversations/context.py:125   ContextBreakdown（字符字段全部保留，新增 token 字段）
backend/app/services/conversations/context.py:303   build_breakdown(..., budget_tokens=..., parts_tokens=...)
backend/app/services/conversations/context.py:84    tokens_for_parts(parts)
```

- **字符字段一个不动**，token 字段是**新增**的一组：`budget_tokens / used_tokens /
  system_tokens / agent_prompt_tokens / skills_tokens / mode_hint_tokens / memory_tokens /
  summary_tokens / history_tokens / tool_result_tokens / overhead_tokens / tool_spec_tokens`，
  外加派生的 `request_tokens`；
- **标明是估算**：payload 里带 `token_estimated=true` 与 `token_source="chars-3.2"`，
  前端据此显示「估算」，不让人把它当精确值；
- **system 内部 5 项**（agent / skills / mode / memory / summary）的 token 分项由
  `tokens_for_parts` 从字符分项折算，与消息侧同一个系数；
- **调用点只有一处**：

```
backend/app/services/agents/runtime/agent_runtime.py:598   AgentRuntime._context_breakdown(state)
backend/app/services/agents/runtime/agent_runtime.py:471   context_parts（system 内部的字符分项）
```

改这一处就同时覆盖 `run.started` 与 `model.request` 两个事件。

### 3.3 分项加总必须等于总数

逐项 `ceil` 会在每一段边界丢掉小数，`sum(ceil(ci/3.2))` 常常比 `ceil(sum(ci)/3.2)` 大几分，
于是「分项加起来 ≠ 总数」。所以用**累积舍入**（`backend/app/services/conversations/context.py:84`）：
第 i 段的 token = `ceil(前缀字符和/3.2) - ceil(前一前缀/3.2)`。

于是恒等式成立：

- `used_tokens == ceil(used_chars / 3.2)`；
- `system_tokens + history_tokens + tool_result_tokens + overhead_tokens == used_tokens`；
- `request_tokens == used_tokens + tool_spec_tokens`（前端展示的那几行加起来正好是请求总量）。

system 内部 5 项之和 **≤** `system_tokens`：差额是消息分隔符与团队清单——
这与字符口径同源（`agent_prompt_chars` 等 5 项之和不等于 `system_chars`），不是新问题。

### 3.4 默认关闭，关着时 payload 逐字节不变

```
backend/app/core/config.py:497   context_token_breakdown_enabled: bool = False
```

开关关着时，`ContextBreakdown.to_dict()`（`backend/app/services/conversations/context.py:204`）把整组
token 字段从 payload 里剔掉——**一个 token 字段都不出现**，键名与顺序都与从前一致，
序列化出来的字节相同。字段级契约测试也按开关分两套断言。

### 3.5 前端呈现

```
frontend/src/types.ts:594                     ContextBreakdown（新增接口）
frontend/src/features/runs/RunsPanel.tsx:9    CONTEXT_SEGMENTS（字符口径分项）
frontend/src/features/runs/RunsPanel.tsx:18   CONTEXT_SEGMENTS_TOKENS（token 口径分项）
```

运行页改读 `payload.context`（预算口径那套），并按 `ContextBreakdown` 接口取值——
不再有 `Record<string,unknown>` 的硬断言。token 那一组是**可选字段**：服务端没开启估算时
显示「—」（不是 0：「不知道」不等于「零」），并且不铺一张全是「—」的表。

界面上标明「估算」：标题是「最近一轮上下文 · N 字符 · M token（估算）」。

## 4. 边界

- **估算就是估算**：3.2 字符/token 对中文偏乐观、对代码偏保守。它用来回答
  「这次请求大概占多少上下文」，不用来计费——真实用量仍然只认模型上报的 usage。
- **两套分解口径仍然分开**：token 侧只挂在 `payload.context`（预算口径）上。
  `payload.context_breakdown`（5 段字符口径，见
  `backend/app/services/agents/runtime/agent_harness.py:120`）保持逐字节不变，只为兼容历史事件。
- **预算仍然只有字符一套**：`budget_tokens` 是同一个字符预算换算出来的对照值，
  不是模型上下文窗口。仓库里没有窗口元数据（`context_window` / `max_input_tokens` 之类），
  所以「离窗口还差多远」这个问题依然答不了。
- **续跑时 system 构成不可还原**：从检查点续跑拿不到拼装过程，
  `system_parts_known=false`，system 内部 5 项的 token 同样留 0。

## 5. 测试

`backend/tests/models/test_token_estimation.py`：

- 空消息 / `content=None` 不计字符；
- 纯中文、纯代码都按字符折算；
- 多模态 `content` 片段列表只数 `text` 片段；
- `estimate_tokens == estimate_input_tokens + model_max_output_tokens`（向后兼容）。

`backend/tests/conversations/test_context_breakdown.py`：

- 开关关着：payload 的键名与顺序与从前一致，且没有任何 token 字段
  （`backend/tests/conversations/test_context_breakdown.py:375` 钉住字符字段集）；
- 开关打开：多出整组 token 字段（`backend/tests/conversations/test_context_breakdown.py:398`）；
- 各分项 token 之和 == 总 token；`used_tokens == ceil(used_chars/3.2)`。

`frontend/src/features/runs/RunsPanel.test.tsx`：

- 有 token 估算时给出 token 分项，并标明是估算；
- 缺 token 字段时降级显示「—」，不崩也不编数字。

## 6. 明确不做

- **不引入 tiktoken / 按模型分家的 tokenizer**：会与具体模型绑定，跨 provider 的
  预算口径就散掉了。估算就是估算。
- **不做精确 token 计数**：精确值来自模型上报的 usage，不来自本地估算。
- **不改 `estimate_tokens` 的语义**：它服务配额预留，改了会动结算。
- **不把 token 估算写进 `runs.prompt_tokens`**：那是真实计量，估算值写进去会让报表
  看起来像真的。
- **不给旧的 5 段口径（`payload.context_breakdown`）加 token 字段**：两套口径不能互相
  比较，token 侧只挂一套；而且那个 dict 的字段之和被
  `backend/tests/execution/test_runs.py` 断言等于 `total_chars`，多一个字段就废。
- **不做 token 预算**：仍然只有字符预算，token 只是同一份占用的另一种单位。
- **不做「按 token 排序 / 按 token 裁剪」**：裁剪策略见 [context-trim.md](context-trim.md)，
  换单位不改策略。

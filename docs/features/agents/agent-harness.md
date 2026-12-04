# Agent Harness（可独立搬走的循环）

> 状态：已落地。循环在 `app/harness/`，平台接线在 `app/services/agents/agent_harness.py`。
> 形态借鉴 [pi](https://github.com/earendil-works/pi) 的 `agentLoop`：
> **一条 async generator 循环 + 几个命名清楚的钩子 + 一层薄外壳**。

## 1. 为什么要有这个包

重构前 `AgentRuntime` 里有**两份循环**：`_run_loop`（非流式）与 `_respond_stream`
（流式）各自实现了一遍轮次、预算、工具编排与收尾。它们已经开始分叉：

| 行为 | 重构前 | 后果 |
|---|---|---|
| 请求前裁剪上下文 | 只有非流式调 `_trim_context` | 流式对话越长越容易撑爆上下文 |
| 续跑起始轮次 | 只有非流式认 `start_iteration` | 审批续跑后流式的事件轮次从 1 倒退 |
| 预算 / 超轮次 / 异常分支 | 两处各写一遍 | 改一处漏一处 |

现在只有一条循环，两个入口都只是消费者。

## 2. 分层

```
app/harness/                 ← 零平台依赖，只 import 标准库
├── types.py    ToolCall / Reply / ToolOutcome / RunResult
├── events.py   RunStarted … RunFinished（事件是唯一出口）
├── context.py  RunContext（消息、工具、轮次、上层口袋）
├── ports.py    ModelPort / ToolPort（Protocol）
├── hooks.py    Hooks（prepare_request / budget_exhausted / finish_turn /
│               before_tool_call / after_tool_call / on_finish）
├── loop.py     agent_loop() —— 唯一那条循环；run_loop() 是「收干」
└── errors.py   HarnessError / ToolApprovalInterrupt

app/services/agents/agent_harness.py ← 适配器：ORM → RunContext，
                                Gateway → ModelPort，_run_tool → ToolPort，
                                事件 → RunEvent + SSE 帧
```

**依赖方向是单向的**：平台可以 import harness，harness 不知道平台存在。
`tests/agents/test_harness.py` 里有一条测试专门守着这条线（扫源码里有没有 `from app.`）。

## 3. 两个入口，一条循环

```python
# 非流式：把流跑到头，只取 RunFinished
return await HarnessRun(self, db, state).run()

# 流式：同一条流，逐个事件编码成 SSE
async for frame in HarnessRun(self, db, state).stream():
    yield frame
```

`respond` / `respond_stream` / `resume` 三个入口现在都是这两行之一。
**流式不再是「另一种循环」，而是「另一种消费方式」**——这也是 Pi 最值得借的一点。

## 4. 事件契约

| 事件 | 何时发出 | 平台侧用途 |
|---|---|---|
| `RunStarted` | 循环开始 | SSE `run.started` |
| `TurnStarted` | `prepare_request` **之后**、模型调用之前 | RunEvent `model.request`（带上下文分解） |
| `TextDelta` | 模型流式输出 | SSE `delta` |
| `ReplyReceived` | 一轮回复完整 | RunEvent `model.response`、用量累加 |
| `BudgetExhausted` | 预算用尽 | SSE 收尾文本 |
| `ToolStarted` / `ToolFinished` | 每次工具调用前后 | SSE `tool.call` / `tool.result` |
| `TurnFinished` | 工具结果已写回消息 | —— |
| `RunFinished` | 收尾（落库）**之后** | SSE `completed` |

顺序上有一个必须守住的点：`on_finish`（写 `Message`、提交事务）在
`RunFinished` **之前** await 完，否则客户端会先收到「完成」、后落库。

## 5. 钩子表

| 钩子 | 默认行为 | 平台实现 |
|---|---|---|
| `prepare_request` | 空操作 | `_trim_context`（流式与非流式共用） |
| `budget_exhausted` | 返回 None | 读 `state` 的 token 合计 |
| `finish_turn` | `"end"` | 未覆盖（保留给「必须调工具」类策略） |
| `before_tool_call` | 放行 | 未覆盖（策略仍在 `ToolGateway` 里） |
| `after_tool_call` | 原样返回 | 未覆盖（旁路逻辑仍在 `_maybe_offload`） |
| `on_finish` | 空操作 | `_finish`：写消息、记指标、提交 |
| `build_assistant_message` / `build_tool_message` | OpenAI 形状 | 复用 `AgentRuntime` 的静态方法 |

> 治理链（Schema → Policy → 审批 → Audit）**没有被拆成钩子**，仍然完整地留在
> `ToolGateway` 里。钩子只负责「循环内部的决定」，不负责合规。

## 6. 怎么整体搬走

包内没有任何平台 import，所以搬走只要两步：

```bash
git mv backend/app/harness packages/agent-harness/agent_harness
# 加一个 pyproject.toml（setuptools，零依赖），把 import 改成 agent_harness
```

`tests/agents/test_harness.py` 只依赖标准库与这个包，可以直接跟着搬。
这也是为什么它现在敢放在 `backend/app/` 里面：**位置在 backend，依赖不在 backend**。

## 7. 验证

```bash
cd backend
.venv/Scripts/python.exe -m pytest tests/agents/test_harness.py -q   # 18 条，纯内存
.venv/Scripts/python.exe -m pytest -q                         # 全量回归
```

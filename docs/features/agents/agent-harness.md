# Agent Harness（可独立搬走的循环）

> 状态：已落地。循环已抽成独立包 `prism-harness`（`packages/harness/`），平台接线在 `app/services/agents/runtime/agent_harness.py`。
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
packages/harness/src/prism_harness/   ← 零平台依赖，只 import 标准库
├── types.py    ToolCall / Reply / ToolOutcome / RunResult
├── events.py   RunStarted … RunFinished（事件是唯一出口）
├── context.py  RunContext（消息、工具、轮次、上层口袋）
├── ports.py    ModelPort / ToolPort（Protocol）
├── hooks.py    Hooks（prepare_request / budget_exhausted / finish_turn /
│               before_tool_call / after_tool_call / on_finish）
├── loop.py     agent_loop() —— 唯一那条循环；run_loop() 是「收干」
└── errors.py   HarnessError / ToolApprovalInterrupt

backend/app/services/agents/runtime/agent_harness.py ← 适配器：ORM → RunContext，
                                Gateway → ModelPort，_run_tool → ToolPort，
                                事件 → RunEvent + SSE 帧
```

**依赖方向是单向的**：平台可以 import harness，harness 不知道平台存在。
`packages/harness/tests/test_harness.py` 里有一条测试专门守着这条线（扫源码里有没有 `from app.`）。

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
| `BudgetExhausted` | token 预算用尽 | SSE 收尾文本 |
| `LimitReached` | 硬上限（时长 / 工具次数）截断 | SSE `run.limit_reached` + RunEvent `run.limit_reached` |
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
| `limit_reached` | 一句中文说明 | 记 `run.limit_reached` 事件（带 reason / used / limit） |
| `tool_budget_outcome` | 造一条 error 结果 | 与真实工具结果同形的 `ToolCallOutcome`（带 `data["raw"]`） |
| `build_assistant_message` / `build_tool_message` | OpenAI 形状 | 复用 `AgentRuntime` 的静态方法 |

> 治理链（Schema → Policy → 审批 → Audit）**没有被拆成钩子**，仍然完整地留在
> `ToolGateway` 里。钩子只负责「循环内部的决定」，不负责合规。

## 6. 运行时硬上限（时长 / 工具调用次数）

`LoopConfig` 上除了 `max_turns`（模型往返轮次），还有三个**显式参数**：

| 参数 | 语义 | 0 / None |
|---|---|---|
| `max_duration_seconds` | 整次运行的墙钟上限 | 不限 |
| `max_tool_calls` | 整次运行**真正执行**的工具调用次数 | 不限 |
| `repeated_tool_call_limit` | 同一工具 + 同一组参数连续出现的次数上限 | 关闭 |

这些实现上的决定，都是踩过才定下来的：

1. **时长要在两个位置检查**：进轮次之前（上一轮的工具很慢）与模型回复之后
   （这一轮的模型很慢）。只查一处，总有一类慢法漏网。
2. **超上限不算失败**：用已有文本 + 一句说明收尾，运行状态仍是成功——否则
   一次「跑太久」会在报表里变成错误率。
3. **超次数的工具调用仍要回结果**。工具调用的 id 必须成对出现，少一条
   `tool` 消息，下一轮请求会被上游直接拒绝。所以循环不执行它，但仍产出一条
   `status="error"`、`error_code="tool_call_budget_exhausted"` 的结果；这条结果的
   具体形状由 `tool_budget_outcome` 钩子决定（平台侧要带 `data["raw"]`，
   否则 `build_tool_message` 会在收尾时 KeyError）。
4. **重复调用按签名识别**。同一工具 + 同一组参数连续出现超过
   `repeated_tool_call_limit`（默认 40）时，不再执行后续调用；与「总次数上限」
   不同，这条只抓模型原地打转。该检查在工具循环之外按签名链计算，跟工具
   执行结果无关。

`max_duration_seconds` / `max_tool_calls` 默认 0（关闭），对现有部署行为零影响；
`repeated_tool_call_limit` 默认 40。运维可在「运行时配置」里按租户调整，
见 [runtime-settings.md](../operations/runtime-settings.md) §3.2。

## 7. 独立包边界

循环已抽成 `packages/harness/` 下的 `prism-harness` 分发包：

- 包内只 import 标准库，`pyproject.toml` 的 `dependencies = []`；
- backend 通过 [requirements/core.txt](../../../backend/requirements/core.txt) 的 `-e ../packages/harness` 使用它，
  镜像里对应 `backend/Dockerfile` 的 `COPY packages/harness /packages/harness`；
- 包自带 `tests/test_harness.py`，其中 `test_package_does_not_import_host` 扫描源码，
  确认没有 `from app.` / `import app.`；
- 包的 ruff / mypy / pytest 由 CI 的 `harness` job 与 `scripts/check_all.py` 独立运行。

要把循环用到别的宿主，只需实现 `ModelPort` / `ToolPort` 两个 Protocol，并按需覆盖 `Hooks`。
平台的 ORM、审批、配额、SSE 都在适配器里，不进入包。

## 8. 验证

```bash
cd packages/harness
ruff check .
mypy
pytest
```

后端接线回归：

```bash
cd backend
.venv/Scripts/python.exe -m pytest tests/agents/test_agent_tool_loop.py -q  # 适配器接线
.venv/Scripts/python.exe -m pytest -q                         # 全量回归
```

# prism-harness

与平台无关的 Agent Loop：**一条 async generator 循环 + 显式端口 + 命名清楚的钩子**。
包内零第三方依赖，只 import 标准库；模型、工具、存储、审批、配额全部由宿主注入。

```
packages/harness/src/prism_harness/
├── types.py    Reply / ToolCall / ToolOutcome / RunResult
├── events.py   RunStarted … RunFinished（事件是唯一出口）
├── context.py  RunContext（消息、工具、轮次、上层口袋）
├── ports.py    ModelPort / ToolPort（Protocol）
├── hooks.py    Hooks（请求前、预算、工具前后、收尾、消息构造）
├── loop.py     agent_loop() —— 唯一那条循环；run_loop() 是「收干」
└── errors.py   HarnessError / ToolApprovalInterrupt
```

## 安装

```bash
pip install -e packages/harness
pip install -e "packages/harness[test]"   # pytest + ruff + mypy
```

## 最小用法

```python
import asyncio

from prism_harness import LoopConfig, ModelDelta, ModelDone, Reply, RunContext, agent_loop


class Model:
    def __init__(self, reply: Reply) -> None:
        self.reply = reply

    def stream(self, *, messages, tools):
        return self._events()

    async def _events(self):
        if self.reply.text:
            yield ModelDelta(self.reply.text)
        yield ModelDone(self.reply)


class Tools:
    async def invoke(self, call, *, turn):
        raise NotImplementedError("这个示例只有模型回复，没有工具调用")


async def main() -> None:
    cfg = LoopConfig(model=Model(Reply(text="你好")), tools=Tools())
    async for event in agent_loop(RunContext(run_id="run-1"), cfg):
        print(event)


asyncio.run(main())
```

`ModelPort.stream()` 返回 `ModelRetry | ModelDelta | ModelReasoningDelta | ModelDone` 事件流；
`ToolPort.invoke()` 返回一个 `ToolOutcome`。需要人工审批时抛 `ToolApprovalInterrupt`，
循环会挂起而不是把它当成失败。

## 关键不变量

- **只有一条循环**：流式与非流式消费的是同一条事件流，非流式只是把 `RunFinished` 之前的
  事件收干。
- **事件是唯一出口**：观察运行过程请订阅事件，不要改循环。
- **零平台依赖**：`packages/harness/tests/test_harness.py` 会扫描源码，确保没有 `from app.` /
  `import app.`。宿主（Prism 后端）的接线在 `backend/app/services/agents/runtime/agent_harness.py`。
- **收尾顺序**：`on_finish` 在 `RunFinished` 发出之前 await 完，消费者收到「完成」时状态已落好。

## 验证

```bash
cd packages/harness
ruff check .
mypy
pytest
```

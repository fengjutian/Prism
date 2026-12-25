"""与平台无关的 Agent Loop（harness）。

设计要点
--------
* **只有一条循环**：`agent_loop()` 是个 async generator。流式入口转发它的事件，
  非流式入口把它跑到头取结果——不存在第二份「流式专用循环」。
* **零平台依赖**：这个包只 import 标准库。ORM、DB、配额、审批、SSE
  全部由适配器（`app.services.agents.agent_harness`）注入。
* **事件是唯一出口**：想观察运行过程就订阅事件，而不是改循环。

因此它是可以整体搬走的：把目录挪到任何仓库，加一个 pyproject 就是一个
独立分发包；`tests/agents/test_harness.py` 会检查 Harness 不导入 `app`。
"""

from __future__ import annotations

from .context import RunContext
from .errors import HarnessError, ToolApprovalInterrupt
from .events import (
    BudgetExhausted,
    Event,
    LimitReached,
    ReasoningDelta,
    ReplyReceived,
    RunFinished,
    RunStarted,
    TextDelta,
    ToolFinished,
    ToolStarted,
    TurnFinished,
    TurnStarted,
)
from .hooks import BudgetInfo, Hooks, limit_reached_message
from .loop import LoopConfig, agent_loop, run_loop
from .ports import ModelDelta, ModelDone, ModelEvent, ModelPort, ModelReasoningDelta, ToolPort
from .types import Message, Reply, RunResult, ToolCall, ToolOutcome

__all__ = [
    "BudgetExhausted",
    "BudgetInfo",
    "Event",
    "HarnessError",
    "Hooks",
    "LimitReached",
    "LoopConfig",
    "Message",
    "ModelDelta",
    "ModelDone",
    "ModelEvent",
    "ModelPort",
    "ModelReasoningDelta",
    "ReasoningDelta",
    "Reply",
    "ReplyReceived",
    "RunContext",
    "RunFinished",
    "RunResult",
    "RunStarted",
    "TextDelta",
    "ToolApprovalInterrupt",
    "ToolCall",
    "ToolFinished",
    "ToolOutcome",
    "ToolPort",
    "ToolStarted",
    "TurnFinished",
    "TurnStarted",
    "agent_loop",
    "limit_reached_message",
    "run_loop",
]

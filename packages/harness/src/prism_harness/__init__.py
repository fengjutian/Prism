"""与平台无关的 Agent Loop（prism_harness）。

设计要点
--------
* **只有一条循环**：`agent_loop()` 是个 async generator。流式入口转发它的事件，
  非流式入口把它跑到头取结果——不存在第二份「流式专用循环」。
* **零平台依赖**：这个包只 import 标准库。ORM、DB、配额、审批、SSE
  全部由宿主的适配器注入。
* **事件是唯一出口**：想观察运行过程就订阅事件，而不是改循环。

宿主（Prism 后端）的接线在 `backend/app/services/agents/runtime/agent_harness.py`；
`tests/test_harness.py` 会扫描源码，确认包内不导入宿主模块。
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

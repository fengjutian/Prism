"""循环产出的事件。

**事件是这条循环唯一的外部可见面**：非流式消费者跑到 `RunFinished` 取结果，
流式消费者把中间事件编码成 SSE。两份入口不再各写一遍循环，
差别只在「怎么消费这条流」。
"""

from __future__ import annotations

from dataclasses import dataclass

from .types import Reply, RunResult, ToolCall, ToolOutcome


@dataclass(frozen=True)
class RunStarted:
    run_id: str


@dataclass(frozen=True)
class TurnStarted:
    """一轮开始。此时 `prepare_request` 已经跑过，消息就是真正要发出去的那份。"""

    turn: int


@dataclass(frozen=True)
class ModelRetry:
    kind: str
    until_ms: int


@dataclass(frozen=True)
class TextDelta:
    text: str


@dataclass(frozen=True)
class ReasoningDelta:
    """模型的内部思考增量；只供实时展示，不属于最终回答。"""

    text: str


@dataclass(frozen=True)
class ReplyReceived:
    turn: int
    reply: Reply


@dataclass(frozen=True)
class BudgetExhausted:
    turn: int
    used: int
    limit: int


@dataclass(frozen=True)
class LimitReached:
    """运行时硬上限截断（轮次 / 时长 / 工具调用次数）。

    与 `BudgetExhausted` 分开：那是**token 预算**的软保险丝，这里是运维设的
    硬上限。两者给用户看的话术与审计事件都不同，合并会让「为什么停」变得不可查。
    """

    turn: int
    reason: str  # "iterations" | "duration" | "tool_calls"
    used: float
    limit: float


@dataclass(frozen=True)
class ToolStarted:
    turn: int
    call: ToolCall


@dataclass(frozen=True)
class ToolFinished:
    turn: int
    call: ToolCall
    outcome: ToolOutcome


@dataclass(frozen=True)
class TurnFinished:
    """一轮结束（工具结果已经写回消息列表）。"""

    turn: int
    reply: Reply


@dataclass(frozen=True)
class RunFinished:
    """最后一条事件。发出它之前 `on_finish` 已经跑完（落库在流之前）。"""

    result: RunResult


Event = (
    RunStarted
    | TurnStarted
    | ModelRetry
    | TextDelta
    | ReasoningDelta
    | ReplyReceived
    | BudgetExhausted
    | LimitReached
    | ToolStarted
    | ToolFinished
    | TurnFinished
    | RunFinished
)

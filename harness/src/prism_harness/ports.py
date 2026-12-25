"""循环依赖的两个端口。

用 Protocol 而不是基类：平台侧可以拿一个普通对象/闭包直接满足它，
不必继承任何东西。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any, Protocol

from .events import ModelRetry
from .types import Reply, ToolCall, ToolOutcome


class ModelDelta:
    __slots__ = ("text",)

    def __init__(self, text: str) -> None:
        self.text = text


class ModelReasoningDelta:
    """模型的增量思考文本，与正文分开，不参与最终回复。"""

    __slots__ = ("text",)

    def __init__(self, text: str) -> None:
        self.text = text


class ModelDone:
    __slots__ = ("reply",)

    def __init__(self, reply: Reply) -> None:
        self.reply = reply


ModelEvent = ModelRetry | ModelDelta | ModelReasoningDelta | ModelDone


class ModelPort(Protocol):
    """模型端口：永远是流式的。

    非流式只是「把流收干」——这与 `ModelProvider.generate()` 的既有实现同构，
    所以上层不需要为两条路径准备两个方法。
    """

    def stream(
        self, *, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None
    ) -> AsyncIterator[ModelEvent]: ...


class ToolPort(Protocol):
    """工具端口：一次调用一个结果。

    审批挂起用异常表达（`ToolApprovalInterrupt`），不在返回值里区分——
    挂起不是「工具跑完了」，不能走正常的结果回灌路径。
    """

    async def invoke(self, call: ToolCall, *, turn: int) -> ToolOutcome: ...

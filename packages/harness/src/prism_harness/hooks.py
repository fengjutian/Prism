"""循环的扩展点。

全部有默认实现：不继承、不覆盖也能跑。上层按需覆盖一个方法，
而不是把整条循环复制一遍。
"""

from __future__ import annotations

import json
from collections.abc import Awaitable
from dataclasses import dataclass
from typing import Any

from .context import RunContext
from .types import Message, Reply, ToolCall, ToolOutcome


@dataclass(frozen=True)
class BudgetInfo:
    """预算耗尽的判定结果（由上层算，循环只负责收尾）。"""

    used: int
    limit: int
    message: str = ""


def limit_reached_message(reason: str, limit: float) -> str:
    """硬上限截断时给用户看的一句话：两种原因必须说清，否则用户只会看到「突然停了」。"""
    if reason == "iterations":
        return f"（本次运行已达到工具调用轮次上限 {int(limit)} 轮，已停止；如需继续，请确认继续执行。）"
    if reason == "duration":
        return f"（本次运行已达到时长上限 {limit:g} 秒，已提前结束。）"
    if reason == "tool_calls":
        return f"（本次运行已达到工具调用次数上限 {int(limit)} 次，已提前结束。）"
    if reason == "repeated_tool_calls":
        return f"（连续 {int(limit)} 轮只请求重复检查，本次运行已提前结束。请查看已有工具结果和产物。）"
    if reason == "repeated_tool_call":
        return (
            f"（同一工具调用连续重复超过 {int(limit)} 次，本次运行已提前结束。"
            "请检查已有工具结果，必要时缩小任务范围或换一种调用方式。）"
        )
    if reason == "exploration_turns":
        return f"（已达到连续 {int(limit)} 轮浏览与读取的上限，本次运行已停止。请查看已有工具结果和产物。）"
    if reason == "repeated_denied_tools":
        return (
            "（连续两轮所需的工具都被策略拒绝或未授权，本次运行已停止。"
            "请根据工具返回的 reason 向用户说明阻塞并请求授权，不要继续探测其他工具。）"
        )
    return "（本次运行已达到运行时上限，已提前结束。）"


class Hooks:
    """默认实现等于「什么都不做，按最朴素的方式收尾」。"""

    async def prepare_request(self, ctx: RunContext) -> None:
        """每次请求前调用，包括第一次。

        裁剪上下文、注入外部信息都在这里做——**流式与非流式共用同一个钩子**，
        不会再出现「只有一条路径记得裁剪」。
        """

    def budget_exhausted(self, ctx: RunContext) -> BudgetInfo | None:
        """这一轮之后预算是否用尽。返回 None 表示未用尽。"""
        return None

    def limit_reached(self, ctx: RunContext, *, reason: str, used: float, limit: float) -> str:
        """硬上限（轮次 / 时长 / 工具调用次数）截断时调用，返回值作为最终回答。

        默认只给一句说明；上层要落审计事件的话覆盖这里。
        """
        return limit_reached_message(reason, limit)

    async def finish_turn(self, ctx: RunContext, reply: Reply) -> str:
        """模型不再请求工具时，决定是否还要再来一轮。

        返回 "end"（默认）结束运行；返回 "continue" 允许再发一次请求。
        """
        return "end"

    async def before_tool_call(self, ctx: RunContext, call: ToolCall) -> ToolOutcome | None:
        """工具执行前的拦截点。返回 outcome 表示**拦下**（不调用端口）。"""
        return None

    def tool_budget_outcome(self, call: ToolCall, *, limit: int) -> ToolOutcome:
        """工具调用次数超上限时回给模型的那条结果。

        循环不自己造：平台上这条结果要走既有的「工具结果 → 模型消息」转换，
        形状由适配器决定（envelope、渲染器名、审计字段）。
        """
        return ToolOutcome(
            status="error",
            error_code="tool_call_budget_exhausted",
            error_message=f"已达到单次运行的工具调用次数上限 {limit} 次，这次调用未执行。",
        )

    async def after_tool_call(self, ctx: RunContext, call: ToolCall, outcome: ToolOutcome) -> ToolOutcome:
        """工具结果的改写点（旁路剥离、脱敏、补渲染器名……）。"""
        return outcome

    async def after_tools(self, ctx: RunContext, outcomes: list[ToolOutcome]) -> None:
        """一轮里**所有**工具跑完之后调用一次。

        需要「按整批结果做事」的场景放这里（比如把产出的图片回灌给模型）：
        逐条 `after_tool_call` 做不到「这一轮有哪些产物」，而这里可以。
        """

    def max_turns_message(self, limit: int) -> str:
        return f"（已达到单次运行的工具调用轮次上限 {limit}，未能给出最终回答。）"

    def build_assistant_message(self, reply: Reply) -> Message:
        """把一轮回复写成 assistant 消息（含 tool_calls）。"""
        if not reply.tool_calls:
            return {"role": "assistant", "content": reply.text}
        return {
            "role": "assistant",
            "content": reply.text or None,
            "tool_calls": [
                {
                    "id": call.id,
                    "type": "function",
                    "function": {
                        "name": call.name,
                        "arguments": json.dumps(call.arguments, ensure_ascii=False),
                    },
                }
                for call in reply.tool_calls
            ],
        }

    def build_tool_message(self, call: ToolCall, outcome: ToolOutcome) -> Message | Awaitable[Message]:
        """把工具结果写成 tool 消息；允许返回 awaitable 以支持异步审核。"""
        payload: dict[str, Any] = {"status": outcome.status}
        if outcome.result is not None:
            payload["result"] = outcome.result
        if outcome.error_code is not None:
            payload["error"] = {"code": outcome.error_code, "message": outcome.error_message}
        return {
            "role": "tool",
            "tool_call_id": call.id,
            "name": call.name,
            "content": json.dumps(payload, ensure_ascii=False),
        }

    async def on_finish(self, ctx: RunContext, result: object) -> None:
        """循环收尾（落库、写汇总）。**在 RunFinished 发出之前** await 完。"""
        return None

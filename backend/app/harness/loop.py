"""唯一的那条循环。

形态照抄 pi 的 `agentLoop`：一个 **async generator**，事件是唯一出口。
非流式不是另一条循环，而是「把这条流跑到头、只取 RunFinished」。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field

from .context import RunContext
from .events import (
    BudgetExhausted,
    Event,
    ReplyReceived,
    RunFinished,
    RunStarted,
    TextDelta,
    ToolFinished,
    ToolStarted,
    TurnFinished,
    TurnStarted,
)
from .hooks import Hooks
from .ports import ModelDelta, ModelDone, ModelPort, ToolPort
from .types import Reply, RunResult


@dataclass
class LoopConfig:
    model: ModelPort
    tools: ToolPort
    hooks: Hooks = field(default_factory=Hooks)
    # 一轮 = 一次模型请求 + 它请求的全部工具。
    max_turns: int = 4


async def agent_loop(ctx: RunContext, cfg: LoopConfig) -> AsyncIterator[Event]:
    """模型 ⇄ 工具循环。

    产出的最后一件事一定是 `RunFinished`；中途挂起由 `ToolApprovalInterrupt`
    抛出，此时不会产出 `RunFinished`。
    """
    hooks = cfg.hooks
    limit = max(1, cfg.max_turns)
    answer = ""
    tool_call_count = 0
    finished = False

    yield RunStarted(ctx.run_id)

    for offset in range(limit):
        turn = ctx.start_turn + offset
        ctx.turn = turn

        # 请求前重建上下文：裁剪、注入、去重都在这一个钩子里。
        await hooks.prepare_request(ctx)
        yield TurnStarted(turn)

        # 流式输出直接透传；完整回复以 ModelDone 为准。
        deltas: list[str] = []
        reply = Reply()
        async for event in cfg.model.stream(messages=ctx.messages, tools=ctx.tools or None):
            if isinstance(event, ModelDelta):
                deltas.append(event.text)
                yield TextDelta(event.text)
            elif isinstance(event, ModelDone):
                reply = event.reply
        text = reply.text or "".join(deltas)
        yield ReplyReceived(turn, reply)

        # 预算保险丝：软上限，不算失败，用已有文本收尾。
        info = hooks.budget_exhausted(ctx)
        if info is not None:
            yield BudgetExhausted(turn, info.used, info.limit)
            answer = text or info.message
            finished = True
            break

        if not reply.tool_calls:
            decision = await hooks.finish_turn(ctx, reply)
            yield TurnFinished(turn, reply)
            if decision == "end":
                answer = text
                finished = True
                break
            # "continue"：再发一轮请求（消耗一次轮次配额）。
            continue

        ctx.append(hooks.build_assistant_message(reply))
        outcomes = []
        for call in reply.tool_calls:
            tool_call_count += 1
            yield ToolStarted(turn, call)
            blocked = await hooks.before_tool_call(ctx, call)
            if blocked is not None:
                outcome = blocked
            else:
                outcome = await cfg.tools.invoke(call, turn=turn)
            outcome = await hooks.after_tool_call(ctx, call, outcome)
            outcomes.append(outcome)
            yield ToolFinished(turn, call, outcome)
            ctx.append(hooks.build_tool_message(call, outcome))
        await hooks.after_tools(ctx, outcomes)
        yield TurnFinished(turn, reply)

    if not finished:
        # 轮次耗尽：还没给出最终回答。这不是错误，运行照样算成功。
        answer = hooks.max_turns_message(limit)

    result = RunResult(answer=answer, turns=ctx.turn, tool_calls=tool_call_count)
    # 收尾在 RunFinished 之前 await 完：消费者收到「完成」时，库已经落好了。
    await hooks.on_finish(ctx, result)
    yield RunFinished(result)


async def run_loop(ctx: RunContext, cfg: LoopConfig) -> RunResult:
    """非流式用法：把流跑到头，只取结果。"""
    async for event in agent_loop(ctx, cfg):
        if isinstance(event, RunFinished):
            return event.result
    raise RuntimeError("agent_loop finished without RunFinished")

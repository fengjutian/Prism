"""`prism_harness` 的行为契约。

这个文件**只 import 标准库与 prism_harness**：包一旦偷偷依赖宿主内部，
这里会先炸。
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from prism_harness import (
    BudgetInfo,
    Hooks,
    LimitReached,
    LoopConfig,
    ModelDelta,
    ModelDone,
    ModelReasoningDelta,
    ReasoningDelta,
    Reply,
    RunContext,
    RunFinished,
    TextDelta,
    ToolApprovalInterrupt,
    ToolCall,
    ToolFinished,
    ToolOutcome,
    TurnStarted,
    agent_loop,
    run_loop,
)


class ScriptedModel:
    """按脚本一轮一轮回复的模型端口。"""

    def __init__(self, *replies: Reply) -> None:
        self.replies = list(replies)
        self.calls: list[list[dict]] = []

    def stream(self, *, messages, tools):
        self.calls.append(list(messages))
        reply = self.replies.pop(0) if self.replies else Reply(text="done")
        return self._events(reply)

    async def _events(self, reply: Reply):
        if reply.text:
            yield ModelDelta(reply.text)
        yield ModelDone(reply)


class ScriptedTools:
    def __init__(self, outcomes: dict[str, ToolOutcome] | None = None) -> None:
        self.outcomes = outcomes or {}
        self.calls: list[ToolCall] = []

    async def invoke(self, call: ToolCall, *, turn: int) -> ToolOutcome:
        self.calls.append(call)
        return self.outcomes.get(call.name, ToolOutcome(status="ok", result={"echo": call.name}))


def ctx(**kwargs) -> RunContext:
    return RunContext(run_id="run_1", **kwargs)


def cfg(model, tools, **kwargs) -> LoopConfig:
    return LoopConfig(model=model, tools=tools, **kwargs)


def collect(agen):
    async def _run():
        return [event async for event in agen]

    return asyncio.run(_run())


# ---------------------------------------------------------------------------
# 基本形态
# ---------------------------------------------------------------------------


def test_repeated_inspections_warn_then_stop_before_executing_again():
    replies = [
        Reply(tool_calls=(ToolCall(id=str(index), name="browser.capture_layout", arguments={"page": index % 2}),))
        for index in range(12)
    ]
    model, tools = ScriptedModel(*replies), ScriptedTools()
    events = collect(agent_loop(ctx(), cfg(model, tools, max_turns=20)))
    assert any(
        "连续重复检查" in message.get("content", "")
        for message in model.calls[-1]
        if message.get("role") == "user"
    )
    assert [event.reason for event in events if isinstance(event, LimitReached)] == ["repeated_tool_calls"]
    assert len(tools.calls) == 9


def test_repeated_identical_tool_calls_stop_before_executing_again():
    replies = [
        Reply(tool_calls=(ToolCall(id=str(index), name="shell.exec", arguments={"command": "ls"}),))
        for index in range(42)
    ]
    model, tools = ScriptedModel(*replies), ScriptedTools()
    events = collect(agent_loop(ctx(), cfg(model, tools, max_turns=50)))
    assert [event.reason for event in events if isinstance(event, LimitReached)] == ["repeated_tool_call"]
    assert len(tools.calls) == 40


@pytest.mark.parametrize("period", [2, 3, 4])
def test_short_cycle_stops_before_next_call(period):
    replies = [
        Reply(tool_calls=(ToolCall(id=str(i), name="query", arguments={"page": i % period}),))
        for i in range(16)
    ]
    tools = ScriptedTools()
    config = cfg(ScriptedModel(*replies), tools, max_turns=20, repeated_tool_call_limit=12)
    events = collect(agent_loop(ctx(), config))
    assert len(tools.calls) == 12
    assert [event.reason for event in events if isinstance(event, LimitReached)] == ["repeated_tool_call"]


def test_cycle_break_and_disabled_limit_allow_progress():
    for pages, limit in [([0, 1] * 3 + [2] + [0, 1] * 3, 6), ([0, 1] * 8, 0)]:
        replies = [
            Reply(tool_calls=(ToolCall(id=str(i), name="query", arguments={"page": page}),))
            for i, page in enumerate(pages)
        ]
        tools = ScriptedTools()
        config = cfg(ScriptedModel(*replies), tools, max_turns=20, repeated_tool_call_limit=limit)
        asyncio.run(run_loop(ctx(), config))
        assert len(tools.calls) == len(pages)


@pytest.mark.parametrize("stage", ["model", "hook", "tool"])
def test_swallowed_cancellation_cannot_start_another_operation(stage):
    async def swallow_cancel():
        task = asyncio.current_task()
        assert task is not None
        task.cancel()
        try:
            await asyncio.sleep(0)
        except asyncio.CancelledError:
            return

    class Model(ScriptedModel):
        async def _events(self, reply):
            if stage == "model":
                await swallow_cancel()
            yield ModelDone(reply)

    class Before(Hooks):
        async def before_tool_call(self, ctx, call):
            if stage == "hook":
                await swallow_cancel()
            return None

    class Tools(ScriptedTools):
        async def invoke(self, call, *, turn):
            if stage == "tool":
                await swallow_cancel()
            return await super().invoke(call, turn=turn)

    model = Model(Reply(tool_calls=(ToolCall(id="a", name="first"), ToolCall(id="b", name="second"))))
    tools = Tools()
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(run_loop(ctx(), cfg(model, tools, hooks=Before())))
    assert [call.name for call in tools.calls] == (["first"] if stage == "tool" else [])
    assert len(model.calls) == 1


@pytest.mark.parametrize("progress", ["none", "results", "page", "disabled"])
def test_search_intent_requires_unchanged_evidence_and_filters(progress):
    class Search(ScriptedTools):
        async def invoke(self, call, *, turn):
            self.calls.append(call)
            result = {"request_id": str(turn), "hits": [turn if progress == "results" else 1]}
            return ToolOutcome(status="succeeded", result=result)

    queries = ["find RED shoes", "search for red  shoes", "请查询红鞋", "look up red shoes", "red shoes?"]
    # Keep the same intent for nine turns while changing the query wording.
    queries[2] = "please find red shoes。"
    replies = [
        Reply(tool_calls=(ToolCall(
            id=str(i), name="web_search",
            arguments={"query": queries[i % len(queries)], "page": i if progress == "page" else 1},
        ),))
        for i in range(12)
    ]
    model, tools = ScriptedModel(*replies), Search()
    config = cfg(model, tools, max_turns=20, repeated_tool_call_limit=0 if progress == "disabled" else 40)
    events = collect(agent_loop(ctx(), config))
    reasons = [event.reason for event in events if isinstance(event, LimitReached)]
    if progress == "none":
        assert reasons == ["repeated_tool_calls"]
        assert len(tools.calls) == 9
        assert any("连续搜索" in str(message.get("content")) for message in model.calls[-1])
    else:
        assert not reasons
        assert len(tools.calls) == 12


def test_changed_tool_arguments_reset_the_repeated_call_streak():
    replies = [
        Reply(tool_calls=(ToolCall(id=str(index), name="shell.exec", arguments={"command": str(index)}),))
        for index in range(45)
    ]
    model, tools = ScriptedModel(*replies), ScriptedTools()
    result = asyncio.run(run_loop(ctx(), cfg(model, tools, max_turns=50)))
    assert result.tool_calls == 45


def test_repeated_tool_call_guard_can_be_disabled():
    replies = [
        Reply(tool_calls=(ToolCall(id=str(index), name="shell.exec", arguments={"command": "ls"}),))
        for index in range(45)
    ]
    model, tools = ScriptedModel(*replies), ScriptedTools()
    result = asyncio.run(run_loop(ctx(), cfg(model, tools, max_turns=50, repeated_tool_call_limit=0)))
    assert result.tool_calls == 45


def test_write_resets_repeated_inspection_detection():
    read = Reply(tool_calls=(ToolCall(id="read", name="local_directory.stat"),))
    write = Reply(tool_calls=(ToolCall(id="write", name="local_directory.write"),))
    model = ScriptedModel(*([read] * 7), write, *([read] * 7), Reply(text="done"))
    result = asyncio.run(run_loop(ctx(), cfg(model, ScriptedTools(), max_turns=20)))
    assert result.answer == "done"
    assert result.tool_calls == 15


def test_exploration_budget_counts_distinct_inspections():
    replies = [
        Reply(tool_calls=(ToolCall(id=str(index), name="local_directory.stat", arguments={"path": str(index)}),))
        for index in range(1002)
    ]
    model, tools = ScriptedModel(*replies), ScriptedTools()
    events = collect(agent_loop(ctx(), cfg(model, tools, max_turns=1002)))
    assert any(
        "最小可交付版本" in message["content"] for message in model.calls[12] if message.get("role") == "user"
    )
    assert [event.reason for event in events if isinstance(event, LimitReached)] == ["exploration_turns"]
    assert len(tools.calls) == 1000


def test_implementation_resets_exploration_budget():
    replies = [
        Reply(tool_calls=(ToolCall(id=str(index), name="browser.navigate", arguments={"url": str(index)}),))
        for index in range(26)
    ]
    write = Reply(tool_calls=(ToolCall(id="write", name="local_directory.write"),))
    model = ScriptedModel(*replies[:13], write, *replies[13:], Reply(text="done"))
    result = asyncio.run(run_loop(ctx(), cfg(model, ScriptedTools(), max_turns=30)))
    assert result.answer == "done"
    assert result.tool_calls == 27


def test_explain_tool_access_counts_toward_inspection_repeats():
    replies = [
        Reply(
            tool_calls=(
                ToolCall(
                    id=str(index),
                    name="agent.explain_tool_access",
                    arguments={"tool_name": "shell.exec"},
                ),
            )
        )
        for index in range(12)
    ]
    model, tools = ScriptedModel(*replies), ScriptedTools()
    events = collect(agent_loop(ctx(), cfg(model, tools, max_turns=20)))
    assert any(
        "连续重复检查" in message.get("content", "")
        for message in model.calls[-1]
        if message.get("role") == "user"
    )
    assert [event.reason for event in events if isinstance(event, LimitReached)] == ["repeated_tool_calls"]
    assert len(tools.calls) == 8


def test_repeated_denied_tool_stops_after_two_identical_turns():
    denied = ToolOutcome(status="denied", error_code="policy_denied", error_message="no")
    tools = ScriptedTools({"shell.exec": denied})
    reply = Reply(tool_calls=(ToolCall(id="c", name="shell.exec", arguments={"command": "ls"}),))
    model = ScriptedModel(reply, reply, reply, Reply(text="done"))
    events = collect(agent_loop(ctx(), cfg(model, tools, max_turns=10)))
    assert [event.reason for event in events if isinstance(event, LimitReached)] == ["repeated_denied_tools"]
    assert len(tools.calls) == 2


def test_repeated_denied_access_diagnosis_stops_run():
    diagnosis = ToolOutcome(
        status="succeeded",
        result={
            "tool_name": "shell.exec",
            "registered": True,
            "offered_this_turn": False,
            "policy_allowed": False,
        },
    )
    tools = ScriptedTools({"agent.explain_tool_access": diagnosis})
    reply = Reply(
        tool_calls=(ToolCall(id="c", name="agent.explain_tool_access", arguments={"tool_name": "shell.exec"}),)
    )
    model = ScriptedModel(reply, reply, reply, Reply(text="done"))
    events = collect(agent_loop(ctx(), cfg(model, tools, max_turns=10)))
    assert [event.reason for event in events if isinstance(event, LimitReached)] == ["repeated_denied_tools"]
    assert len(tools.calls) == 2


def test_single_turn_returns_answer():
    model = ScriptedModel(Reply(text="你好"))
    events = collect(agent_loop(ctx(), cfg(model, ScriptedTools())))

    assert isinstance(events[-1], RunFinished)
    assert events[-1].result.answer == "你好"
    assert events[-1].result.turns == 1
    assert events[-1].result.tool_calls == 0


def test_answer_falls_back_to_streamed_deltas():
    """provider 只发 delta、reply.text 为空时不能丢答案。"""

    class DeltaOnly:
        def stream(self, *, messages, tools):
            return self._events()

        async def _events(self):
            yield ModelDelta("分")
            yield ModelDelta("段")
            yield ModelDone(Reply())

    events = collect(agent_loop(ctx(), cfg(DeltaOnly(), ScriptedTools())))
    assert events[-1].result.answer == "分段"


def test_reasoning_delta_is_forwarded_but_not_part_of_answer():
    class ReasoningModel:
        def stream(self, *, messages, tools):
            return self._events()

        async def _events(self):
            yield ModelReasoningDelta("先想一想")
            yield ModelDelta("答案")
            yield ModelDone(Reply(text="答案"))

    events = collect(agent_loop(ctx(), cfg(ReasoningModel(), ScriptedTools())))

    assert [event.text for event in events if isinstance(event, ReasoningDelta)] == ["先想一想"]
    assert events[-1].result.answer == "答案"


def test_tool_loop_appends_messages_in_order():
    call = ToolCall(id="c1", name="search", arguments={"q": "x"})
    model = ScriptedModel(Reply(tool_calls=(call,)), Reply(text="查到了"))
    tools = ScriptedTools()

    events = collect(agent_loop(ctx(messages=[{"role": "user", "content": "hi"}]), cfg(model, tools)))

    result = events[-1].result
    assert result.turns == 2
    assert result.tool_calls == 1
    assert result.answer == "查到了"
    # 工具真的被调了一次
    assert [c.name for c in tools.calls] == ["search"]


def test_tool_messages_are_written_back():
    call = ToolCall(id="c1", name="search", arguments={})
    model = ScriptedModel(Reply(tool_calls=(call,)), Reply(text="ok"))
    context = ctx(messages=[{"role": "user", "content": "hi"}])

    collect(agent_loop(context, cfg(model, ScriptedTools())))

    roles = [message["role"] for message in context.messages]
    # 最终回答不在 messages 里：它由平台落成 assistant 消息行（_finish）。
    assert roles == ["user", "assistant", "tool"]
    assert context.messages[2]["tool_call_id"] == "c1"


# ---------------------------------------------------------------------------
# 策略钩子
# ---------------------------------------------------------------------------


def test_prepare_request_runs_before_every_turn_including_the_first():
    seen: list[int] = []

    class Hook(Hooks):
        async def prepare_request(self, ctx):
            seen.append(ctx.turn)

    call = ToolCall(id="c1", name="t", arguments={})
    model = ScriptedModel(Reply(tool_calls=(call,)), Reply(text="ok"))
    collect(agent_loop(ctx(), cfg(model, ScriptedTools(), hooks=Hook())))

    assert seen == [1, 2]


def test_turn_started_is_emitted_after_prepare_request():
    """关键契约：TurnStarted 出现时，消息已经是裁剪后的最终版本。"""
    order: list[str] = []

    class Hook(Hooks):
        async def prepare_request(self, ctx):
            order.append("prepare")

    model = ScriptedModel(Reply(text="ok"))

    async def scenario():
        async for event in agent_loop(ctx(), cfg(model, ScriptedTools(), hooks=Hook())):
            if isinstance(event, TurnStarted):
                order.append("turn_started")

    asyncio.run(scenario())
    assert order == ["prepare", "turn_started"]


def test_budget_exhaustion_stops_loop_and_keeps_text():
    calls: list[int] = []

    class Hook(Hooks):
        def budget_exhausted(self, ctx):
            calls.append(ctx.turn)
            return BudgetInfo(used=100, limit=99, message="（预算用尽）")

    model = ScriptedModel(Reply(text="半截回答"))
    events = collect(agent_loop(ctx(), cfg(model, ScriptedTools(), hooks=Hook())))

    assert events[-1].result.answer == "半截回答"
    assert calls == [1]


def test_budget_message_used_when_no_text():
    class Hook(Hooks):
        def budget_exhausted(self, ctx):
            return BudgetInfo(used=10, limit=10, message="（预算用尽）")

    class SilentModel:
        def stream(self, *, messages, tools):
            return self._events()

        async def _events(self):
            yield ModelDone(Reply())

    events = collect(agent_loop(ctx(), cfg(SilentModel(), ScriptedTools(), hooks=Hook())))
    assert events[-1].result.answer == "（预算用尽）"


def test_max_turns_message_when_loop_never_settles():
    call = ToolCall(id="c1", name="t", arguments={})
    model = ScriptedModel(*[Reply(tool_calls=(call,)) for _ in range(5)])
    events = collect(agent_loop(ctx(), cfg(model, ScriptedTools(), max_turns=2)))

    result = events[-1].result
    assert result.turns == 2
    assert "轮次上限" in result.answer


def test_finish_turn_can_force_another_request():
    """返回 "continue" 时，即使没有工具调用也要再发一轮。"""

    class Hook(Hooks):
        def __init__(self) -> None:
            self.n = 0

        async def finish_turn(self, ctx, reply):
            self.n += 1
            return "continue" if self.n == 1 else "end"

    model = ScriptedModel(Reply(text="第一轮"), Reply(text="第二轮"))
    events = collect(agent_loop(ctx(), cfg(model, ScriptedTools(), hooks=Hook())))

    assert events[-1].result.answer == "第二轮"
    assert events[-1].result.turns == 2


def test_before_tool_call_can_block_without_invoking_port():
    call = ToolCall(id="c1", name="rm", arguments={})

    class Hook(Hooks):
        async def before_tool_call(self, ctx, call):
            return ToolOutcome(status="rejected", error_code="tool_rejected")

    tools = ScriptedTools()
    model = ScriptedModel(Reply(tool_calls=(call,)), Reply(text="好"))
    context = ctx()
    collect(agent_loop(context, cfg(model, tools, hooks=Hook())))

    assert tools.calls == []
    assert '"status": "rejected"' in context.messages[1]["content"]


def test_after_tool_call_can_rewrite_outcome():
    call = ToolCall(id="c1", name="t", arguments={})

    class Hook(Hooks):
        async def after_tool_call(self, ctx, call, outcome):
            return ToolOutcome(status=outcome.status, result={"shrunk": True}, data={"offloaded": True})

    model = ScriptedModel(Reply(tool_calls=(call,)), Reply(text="ok"))
    tools = ScriptedTools({"t": ToolOutcome(status="ok", result={"big": "x" * 1000})})
    context = ctx()
    collect(agent_loop(context, cfg(model, tools, hooks=Hook())))

    assert '"shrunk": true' in context.messages[1]["content"]


# ---------------------------------------------------------------------------
# 续跑、挂起、收尾顺序
# ---------------------------------------------------------------------------


def test_after_tools_runs_once_per_turn_with_all_outcomes():
    seen: list[list[str]] = []

    class Hook(Hooks):
        async def after_tools(self, ctx, outcomes):
            seen.append([outcome.status for outcome in outcomes])

    calls = (
        ToolCall(id="c1", name="a", arguments={}),
        ToolCall(id="c2", name="b", arguments={}),
    )
    model = ScriptedModel(Reply(tool_calls=calls), Reply(text="ok"))
    collect(agent_loop(ctx(), cfg(model, ScriptedTools(), hooks=Hook())))

    assert seen == [["ok", "ok"]]


def test_start_turn_numbers_the_resumed_run():
    model = ScriptedModel(Reply(text="续上了"))
    context = ctx(start_turn=4)
    turns: list[int] = []

    async def scenario():
        async for event in agent_loop(context, cfg(model, ScriptedTools())):
            if isinstance(event, TurnStarted):
                turns.append(event.turn)

    asyncio.run(scenario())
    assert turns == [4]
    assert context.turn == 4


def test_approval_interrupt_propagates_and_blocks_run_finished():
    call = ToolCall(id="c1", name="danger", arguments={})

    class Tools:
        async def invoke(self, call, *, turn):
            raise ToolApprovalInterrupt(turn=turn, tool_name=call.name, payload={"approval_id": "a1"})

    model = ScriptedModel(Reply(tool_calls=(call,)))
    events: list[object] = []

    async def scenario():
        with pytest.raises(ToolApprovalInterrupt) as excinfo:
            async for event in agent_loop(ctx(), cfg(model, Tools())):
                events.append(event)
        return excinfo.value

    error = asyncio.run(scenario())
    assert error.tool_name == "danger"
    assert error.payload == {"approval_id": "a1"}
    assert not any(isinstance(event, RunFinished) for event in events)


def test_on_finish_completes_before_run_finished():
    order: list[str] = []

    class Hook(Hooks):
        async def on_finish(self, ctx, result):
            await asyncio.sleep(0)
            order.append("finish")

    model = ScriptedModel(Reply(text="ok"))

    async def scenario():
        async for event in agent_loop(ctx(), cfg(model, ScriptedTools(), hooks=Hook())):
            if isinstance(event, RunFinished):
                order.append("finished")

    asyncio.run(scenario())
    assert order == ["finish", "finished"]


def test_run_loop_helper_returns_result():
    model = ScriptedModel(Reply(text="ok"))
    result = asyncio.run(run_loop(ctx(), cfg(model, ScriptedTools())))
    assert result.answer == "ok"


def test_text_delta_events_are_forwarded():
    model = ScriptedModel(Reply(text="abc"))
    events = collect(agent_loop(ctx(), cfg(model, ScriptedTools())))
    deltas = [event.text for event in events if isinstance(event, TextDelta)]
    assert deltas == ["abc"]


# ---------------------------------------------------------------------------
# 纯净性
# ---------------------------------------------------------------------------


def test_package_does_not_import_host():
    root = Path(__file__).resolve().parents[1] / "src" / "prism_harness"
    offenders = [
        path.name
        for path in root.glob("*.py")
        if "from app." in path.read_text(encoding="utf-8") or "import app." in path.read_text(encoding="utf-8")
    ]
    assert offenders == []


# ---------------------------------------------------------------------------
# 运行时硬上限（时长 / 工具调用次数）
# ---------------------------------------------------------------------------


class SlowModel(ScriptedModel):
    """先睡一会儿再回复：验证「时长上限」在模型很慢时也生效。"""

    def __init__(self, delay: float, *replies: Reply) -> None:
        super().__init__(*replies)
        self.delay = delay

    async def _events(self, reply: Reply):
        await asyncio.sleep(self.delay)
        async for event in super()._events(reply):
            yield event


def test_iteration_limit_emits_pause_event_before_finishing():
    call = ToolCall(id="c1", name="again", arguments={})
    model = ScriptedModel(Reply(tool_calls=(call,)))
    events = collect(agent_loop(ctx(), cfg(model, ScriptedTools(), max_turns=1)))

    limits = [event for event in events if isinstance(event, LimitReached)]
    assert len(limits) == 1
    assert limits[0].reason == "iterations"
    assert limits[0].used == 1
    assert limits[0].limit == 1
    assert isinstance(events[-1], RunFinished)
    assert events[-1].result.answer


def test_duration_limit_keeps_the_partial_answer():
    model = SlowModel(0.05, Reply(text="前半句"))
    events = collect(agent_loop(ctx(), cfg(model, ScriptedTools(), max_duration_seconds=0.01)))

    limits = [event for event in events if isinstance(event, LimitReached)]
    assert len(limits) == 1
    assert limits[0].reason == "duration"
    assert limits[0].turn == 1
    assert isinstance(events[-1], RunFinished)
    assert events[-1].result.answer.startswith("前半句")
    assert "时长上限" in events[-1].result.answer


def test_duration_limit_skips_tool_execution_when_the_model_was_slow():
    """模型这一轮就把预算烧完了，就不该再去跑工具。"""
    call = ToolCall(id="c1", name="t", arguments={})
    tools = ScriptedTools()
    model = SlowModel(0.05, Reply(tool_calls=(call,)))
    events = collect(agent_loop(ctx(), cfg(model, tools, max_duration_seconds=0.01)))

    assert tools.calls == []
    assert any(isinstance(event, LimitReached) for event in events)


def test_tool_call_limit_blocks_extra_calls_but_keeps_messages_paired():
    calls = (ToolCall(id="c1", name="a", arguments={}), ToolCall(id="c2", name="b", arguments={}))
    model = ScriptedModel(Reply(tool_calls=calls), Reply(text="收尾"))
    tools = ScriptedTools()
    context = ctx()
    events = collect(agent_loop(context, cfg(model, tools, max_tool_calls=1)))

    assert [call.id for call in tools.calls] == ["c1"]
    finished_tools = [event for event in events if isinstance(event, ToolFinished)]
    assert [event.call.id for event in finished_tools] == ["c1", "c2"]
    assert finished_tools[1].outcome.error_code == "tool_call_budget_exhausted"
    # 每个 tool_call 都必须有一条 tool 消息，否则下一轮请求会被上游拒绝。
    assert [message["role"] for message in context.messages] == ["assistant", "tool", "tool"]
    limits = [event for event in events if isinstance(event, LimitReached)]
    assert limits[0].reason == "tool_calls"
    assert events[-1].result.tool_calls == 1


def test_zero_limits_disable_the_caps():
    calls = (ToolCall(id="c1", name="a", arguments={}), ToolCall(id="c2", name="b", arguments={}))
    model = ScriptedModel(Reply(tool_calls=calls), Reply(text="ok"))
    tools = ScriptedTools()
    events = collect(agent_loop(ctx(), cfg(model, tools, max_tool_calls=0, max_duration_seconds=0)))

    assert len(tools.calls) == 2
    assert not any(isinstance(event, LimitReached) for event in events)


def test_limit_message_can_be_overridden_by_the_hook():
    class Hook(Hooks):
        def limit_reached(self, ctx, *, reason, used, limit):
            return "自定义收尾"

    model = SlowModel(0.05, Reply(text=""))
    events = collect(agent_loop(ctx(), cfg(model, ScriptedTools(), hooks=Hook(), max_duration_seconds=0.01)))
    assert events[-1].result.answer == "自定义收尾"

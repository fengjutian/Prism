"""目标持续执行与验收循环的用例（backlog 223）。

循环的三种结局都要钉住：
阶段通过 → 推进下一个阶段；没通过 → 在预算内再补一轮；
被挡住或撞到上限 → 停下来并说清为什么停。
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

from app.services.agents.planning import goal_loop, goal_plan
from app.services.model_providers.model_gateway import ModelReply


class _Recorder:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []

    def event(self, event_type: str, **payload) -> None:
        self.events.append((event_type, payload))


class _Gateway:
    """按脚本回 JSON 的假模型网关。"""

    def __init__(self, replies: list[str]) -> None:
        self._replies = list(replies)
        self.calls = 0

    async def generate(self, *, model, messages, tools=None):
        self.calls += 1
        if not self._replies:
            raise AssertionError("模型调用次数超出脚本预期")
        return ModelReply(text=self._replies.pop(0))


class _Agent:
    model = "test-model"


class _Message:
    content = "把系统做好"


class _State:
    def __init__(self) -> None:
        self.agent = _Agent()
        self.run = type("Run", (), {"agent_id": "a", "conversation_id": "c"})()
        self.run_id = "run-1"
        self.recorder = _Recorder()
        self.user_message = _Message()
        self.estimated_tokens = 0
        self.prompt_tokens = None
        self.completion_tokens = None
        self.tokens_complete = True
        self.provider_id = ""
        self.usage_source = ""
        self.tool_names: list[str] = []
        self.deferred_specs: list[dict] = []


class _Ctx:
    def __init__(self, **data: Any) -> None:
        self.data: dict[str, Any] = dict(data)
        self.turn = 2
        self.start_turn = 1
        self.tools: list[dict] = []


def _plan(titles: list[str]) -> dict[str, Any]:
    plan = goal_plan.new_plan("目标")
    plan["stages"] = [
        {
            "id": f"s{i + 1}",
            "title": title,
            "criteria": [f"{title}做完了"],
            "depends_on": [],
            "status": goal_plan.PENDING,
            "attempts": 0,
            "verdict": "",
            "evidence": [],
            "note": "",
        }
        for i, title in enumerate(titles)
    ]
    plan["started_at"] = time.monotonic()
    plan["insufficient_rounds"] = 0
    return plan


def _reply(payload: dict) -> str:
    return json.dumps(payload, ensure_ascii=False)


def test_a_passing_stage_advances_to_the_next_one():
    ctx = _Ctx(delivery={})
    plan = _plan(["甲", "乙"])
    ctx.data["goal_plan"] = plan
    gateway = _Gateway([_reply({"verdict": "pass", "covered": [1], "missing": []})])
    decision = _run(goal_loop.advance(gateway, _State(), ctx, _Reply("做完了")))
    assert decision["action"] == "continue"
    assert decision["stage"] == ["s2"]
    assert goal_plan.stage_by_id(plan, "s1")["status"] == goal_plan.PASSED


def test_the_last_stage_stops_the_loop():
    ctx = _Ctx(delivery={})
    plan = _plan(["只有这一个"])
    ctx.data["goal_plan"] = plan
    gateway = _Gateway([_reply({"verdict": "pass", "covered": [1], "missing": []})])
    decision = _run(goal_loop.advance(gateway, _State(), ctx, _Reply("做完了")))
    assert decision["action"] == "stop"
    assert decision["reason"] == "all_passed"


def test_an_evidence_gap_asks_for_one_more_round():
    ctx = _Ctx(delivery={})
    plan = _plan(["甲"])
    ctx.data["goal_plan"] = plan
    gateway = _Gateway([_reply({"verdict": "pass", "covered": [], "missing": ["没有证据"]})])
    decision = _run(goal_loop.advance(gateway, _State(), ctx, _Reply("大概做完了")))
    assert decision["action"] == "continue"
    assert goal_plan.stage_by_id(plan, "s1")["status"] == goal_plan.REPAIR


def test_a_blocked_stage_stops_the_loop():
    ctx = _Ctx(delivery={})
    plan = _plan(["甲"])
    ctx.data["goal_plan"] = plan
    gateway = _Gateway([_reply({"verdict": "blocked", "covered": [], "missing": ["需要授权"]})])
    decision = _run(goal_loop.advance(gateway, _State(), ctx, _Reply("做不了")))
    assert decision["action"] == "stop"
    assert decision["reason"] == "blocked"


def test_two_rounds_without_evidence_stop_the_loop():
    ctx = _Ctx(delivery={})
    plan = _plan(["甲"])
    ctx.data["goal_plan"] = plan
    gateway = _Gateway(
        [
            _reply({"verdict": "pass", "missing": []}),
            _reply({"verdict": "pass", "missing": []}),
        ]
    )
    first = _run(goal_loop.advance(gateway, _State(), ctx, _Reply("大概")))
    assert first["action"] == "continue"
    second = _run(goal_loop.advance(gateway, _State(), ctx, _Reply("还是大概")))
    assert second["action"] == "stop"
    assert second["reason"] == "insufficient_evidence"


def test_a_plan_without_stages_stops_immediately():
    ctx = _Ctx(delivery={})
    ctx.data["goal_plan"] = goal_plan.new_plan("目标")
    decision = _run(goal_loop.advance(_Gateway([]), _State(), ctx, _Reply("好了")))
    assert decision["action"] == "stop"
    assert decision["reason"] == "no_plan"


def test_the_budget_limit_stops_the_loop():
    ctx = _Ctx(delivery={})
    plan = _plan(["甲"])
    ctx.data["goal_plan"] = plan
    goal_plan.set_limits(plan, {"turns": 1})
    gateway = _Gateway([_reply({"verdict": "repair", "covered": [], "missing": ["还差点"]})])
    decision = _run(goal_loop.advance(gateway, _State(), ctx, _Reply("再补一轮")))
    assert decision["action"] == "stop"
    assert decision["reason"] == "turns"


def test_the_repair_rounds_are_capped():
    ctx = _Ctx(delivery={})
    plan = _plan(["甲"])
    ctx.data["goal_plan"] = plan
    goal_plan.set_limits(plan, {"turns": goal_loop.MAX_REPAIR_ROUNDS})
    replies = [_reply({"verdict": "repair", "covered": [], "missing": ["还差点"]})] * (
        goal_loop.MAX_REPAIR_ROUNDS + 1
    )
    gateway = _Gateway(replies)
    for _ in range(goal_loop.MAX_REPAIR_ROUNDS - 1):
        decision = _run(goal_loop.advance(gateway, _State(), ctx, _Reply("再补一轮")))
        assert decision["action"] == "continue"
    decision = _run(goal_loop.advance(gateway, _State(), ctx, _Reply("再补一轮")))
    assert decision["action"] == "stop"
    assert decision["reason"] == "turns"


def test_a_passing_stage_still_respects_the_cost_limit():
    """顺利推进时也要判上限：费用上限不能只在「要补做」时才生效。"""
    ctx = _Ctx(delivery={})
    plan = _plan(["甲", "乙"])
    ctx.data["goal_plan"] = plan
    goal_plan.set_limits(plan, {"cost": 10})
    state = _State()
    state.prompt_tokens = 20
    state.completion_tokens = 0
    gateway = _Gateway([_reply({"verdict": "pass", "covered": [1], "missing": []})])
    decision = _run(goal_loop.advance(gateway, state, ctx, _Reply("做完了")))
    assert decision["action"] == "stop"
    assert decision["reason"] == "cost"
    # 阶段确实过了，不能因为预算见底就把它改回「待补做」。
    assert goal_plan.stage_by_id(plan, "s1")["status"] == goal_plan.PASSED


def test_stage_prompt_names_the_current_stage_and_its_criteria():
    ctx = _Ctx()
    plan = _plan(["甲", "乙"])
    goal_loop.attach(ctx, plan, _State())
    text = goal_loop.stage_prompt(plan)
    assert "甲" in text
    assert "甲做完了" in text
    assert "共 2 个阶段" in text


def test_attach_records_the_tool_names_the_plan_was_made_against():
    ctx = _Ctx()
    state = _State()
    state.tool_names = ["local_directory.read", "echo"]
    # 渐进式加载里被降级的工具随时能请求出来，也算「可用」。
    state.deferred_specs = [{"function": {"name": "workspace.run_script"}}]
    goal_loop.attach(ctx, _plan(["甲"]), state)
    assert ctx.data["planned_tools"] == ["local_directory.read", "echo", "workspace.run_script"]


def test_stop_notice_says_why_it_stopped():
    assert "需要你决定" in goal_loop.stop_notice("blocked")
    assert "上限" in goal_loop.stop_notice("turns")
    assert goal_loop.stop_notice("没见过的原因")


def test_budget_stop_reports_the_limit_it_hit():
    ctx = _Ctx()
    plan = _plan(["甲"])
    goal_plan.set_limits(plan, {"cost": 50})
    state = _State()
    state.estimated_tokens = 60
    assert goal_loop.budget_stop(plan, state, ctx) == "cost"


class _Reply:
    def __init__(self, text: str) -> None:
        self.text = text


def _run(coro):
    return asyncio.run(coro)


def test_replan_preserves_prior_stage_and_requires_distinct_receipts():
    plan = _plan(["甲", "乙"])
    first, stage = plan["stages"]
    first["status"] = goal_plan.PASSED
    stage["criteria"] = ["测试通过", "构建成功"]
    receipts = {"tests": {"passed": True, "call_id": "t1"}, "build": {"passed": False, "call_id": "b1"}}
    ctx = _Ctx(goal_plan=plan, delivery={"receipts": receipts})
    gateway = _Gateway([_reply({"verdict": "pass", "covered": [1, 2]})] * 3)

    def advance():
        return _run(goal_loop.advance(gateway, _State(), ctx, _Reply("done")))

    assert advance()["action"] == "continue"
    assert stage["recovery"]["steps"] == [{"criterion": "构建成功", "action": "fix_build"}]
    assert "构建错误" in goal_loop.stage_prompt(plan)
    assert stage["evidence"] == []
    assert advance()["action"] == "continue"
    assert stage["recovery"]["revision"] == 2
    assert "只读" in goal_loop.stage_prompt(plan)
    receipts["build"] = {"passed": True, "call_id": "b2"}
    assert advance()["reason"] == "all_passed"
    assert stage["proof"] == {"1": {"tests": ["t1"]}, "2": {"build": ["b2"]}}
    assert first["status"] == goal_plan.PASSED
    assert "recovery" not in stage

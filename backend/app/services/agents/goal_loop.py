"""目标持续执行与验收循环（backlog 223）。

**在轮次、费用和时间上限内反复检查与修正；达标、阻塞或超限时停止并保留现场。**

这条链路原来只有「复核一次 → 不通过就再补一轮」的雏形
（`continuation.py` 的 `check_draft`），有三个缺口：

1. **不分阶段**：标准一次性抽出、一次性核对，「前半段做到了、后半段没做」
   和「整件事都做完了」在结果里长得一样；
2. **没有预算口径**：补跑几轮合适、几轮算失控，没有能对账的数；
3. **停了就没了**：停下时说不出「卡在哪个阶段、哪些条件没过」。

本模块把循环收成三步：**建计划 → 推进阶段 → 到边界就停**。
计划落在 `ctx.data["goal_plan"]`，每次变更都写一条 `task.goal_plan` 事件，
所以「现场」不是额外的表，而是运行事件流本身。
"""

from __future__ import annotations

import time
from typing import Any

from prism_harness.context import RunContext

from app.services.agents import autonomous_plan, goal_plan, stage_acceptance
from app.services.agents.execution_policy import select_model
from app.services.agents.model_eval import evaluate
from app.services.agents.run_state import RunState

#: 同一个阶段连续几次「证据不足」就停。两次是上限：
#: 第一次可能只是这一轮没产出证据，第二次还拿不到就不是证据的问题了。
MAX_INSUFFICIENT_ROUNDS = 2

_PLAN_PROMPT = (
    "把用户目标拆成若干个**可验收的阶段**，按执行顺序排列。"
    "每个阶段写明：标题、可检查的验收条件（写清验收对象与可观察结果）、"
    "以及依赖的前置阶段序号（没有依赖就留空）。"
    "阶段数控制在 8 个以内；条件要能核对，不要写「做好」「完成」这类无法核对的说法。"
    "不要添加用户没要求的功能。"
    '格式 {"stages":[{"title":"…","criteria":["…"],"depends_on":[]}]}。'
)


async def build_plan(gateway: Any, state: RunState, ctx: RunContext) -> dict[str, Any]:
    """让模型把目标拆成阶段。

    返回的计划里 `stages` 可能为空——模型没给出可用阶段时，
    调用方要退回原来的一次性复核路径，而不是拿一个空计划硬跑。
    """
    delivery = ctx.data.get("delivery") or {}
    raw = await evaluate(
        gateway,
        state,
        _PLAN_PROMPT,
        {
            "goal": delivery.get("goal") or state.user_message.content[:8000],
            "prior": list(delivery.get("prior") or [])[:8],
        },
        model=select_model(state, delivery, "planning"),
    )
    plan = goal_plan.new_plan(delivery.get("goal") or state.user_message.content[:8000])
    plan["stages"] = goal_plan.parse_stages(raw)
    plan["started_at"] = time.monotonic()
    plan["insufficient_rounds"] = 0
    return plan


def plan_of(ctx: RunContext) -> dict[str, Any]:
    """取当前运行的计划；没有就返回空字典。"""
    plan = ctx.data.get("goal_plan")
    return plan if isinstance(plan, dict) else {}


def attach(ctx: RunContext, plan: dict[str, Any]) -> dict[str, Any]:
    """把计划挂到运行上下文里，并记下这次运行开始时的工具名单。

    工具名单是「权限漂移」的基准：计划是按这批工具做的，
    执行到一半出现名单之外的工具，就说明权限变了。
    """
    ctx.data["goal_plan"] = plan
    names = [str(spec.get("function", {}).get("name") or "") for spec in ctx.tools or []]
    ctx.data["planned_tools"] = [name for name in names if name]
    return plan


def stage_prompt(plan: dict[str, Any]) -> str:
    """给模型看的「当前该做什么」。"""
    stage = goal_plan.current_stage(plan)
    if stage is None:
        return ""
    lines = [f"当前阶段：{stage.get('title')}"]
    criteria = [str(item) for item in (stage.get("criteria") or [])]
    if criteria:
        lines.append("本阶段的验收条件（逐条给出证据才能算通过）：")
        lines.extend(f"- {item}" for item in criteria[:10])
    steps = [
        step
        for step in (plan.get("steps") or [])
        if isinstance(step, dict) and step.get("stage") in (None, "", stage.get("id"))
    ]
    if steps:
        rendered = autonomous_plan.render_steps(steps)
        if rendered:
            lines.append("计划中的执行顺序：")
            lines.append(rendered)
    summary = goal_plan.plan_summary(plan)
    if summary["total"] > 1:
        lines.append(f"（共 {summary['total']} 个阶段，已通过 {summary['passed']} 个）")
    return "\n".join(lines)


def budget_stop(plan: dict[str, Any], state: RunState, ctx: RunContext) -> str:
    """检查执行上限。返回停止原因，``""`` 表示还能继续。

    轮次按**本次运行**算（含续跑后的轮次），费用按累计 token 算，
    时间按本次运行挂钟时长算。
    """
    limits = plan.get("limits") or {}
    started = plan.get("started_at")
    seconds = max(0.0, time.monotonic() - float(started)) if isinstance(started, int | float) else 0.0
    reason = goal_plan.exceeded(
        limits,
        turns=max(0, ctx.turn - ctx.start_turn + 1),
        cost=int(state.estimated_tokens or 0),
        seconds=seconds,
    )
    if reason:
        state.recorder.event(
            "task.goal_stop",
            reason=reason,
            turns=max(0, ctx.turn - ctx.start_turn + 1),
            cost=int(state.estimated_tokens or 0),
            seconds=int(seconds),
        )
    return reason


#: 停止原因 → 给用户看的一句话。停在哪儿、为什么停，必须说清楚。
_STOP_NOTICES: dict[str, str] = {
    "blocked": "已停下：当前阶段需要你决定或授权，未继续执行。现场已保留，可以接着说下一步。",
    "insufficient_evidence": "已停下：连续两轮都拿不到这个阶段的验收证据，未继续执行。",
    "no_ready_stage": "已停下：后面的阶段都还卡着，未继续执行。",
    "turns": "已停下：本次运行的轮次上限已到，未继续执行。现场已保留。",
    "cost": "已停下：本次运行的 token 预算已用尽，未继续执行。现场已保留。",
    "seconds": "已停下：本次运行时长上限已到，未继续执行。现场已保留。",
}


def stop_notice(reason: str) -> str:
    """停止原因对应的一句话。未知原因给个兜底，不吞掉信息。"""
    return _STOP_NOTICES.get(reason, "已停下：本次运行没有继续执行，现场已保留。")


async def advance(gateway: Any, state: RunState, ctx: RunContext, reply: Any) -> dict[str, Any]:
    """一轮结束后的阶段推进。

    返回 ``{"action": "continue" | "stop", ...}``：

    - ``continue``：还有阶段没过（或当前阶段要补做），继续下一轮；
    - ``stop``：全部通过、被阻塞、或撞到上限——带 ``reason`` 说明为什么停。
    """
    plan = plan_of(ctx)
    stages = plan.get("stages") or []
    if not stages:
        return {"action": "stop", "reason": "no_plan"}

    stage = goal_plan.current_stage(plan)
    if stage is None:
        # 没有就绪阶段：要么全过了，要么全卡住了。
        status = goal_plan.plan_status(plan)
        reason = "all_passed" if status == "passed" else "no_ready_stage"
        goal_plan.persist(state.recorder, plan)
        return {"action": "stop", "reason": reason, "status": status}

    stage_id = str(stage.get("id"))
    goal_plan.set_stage(plan, stage_id, status=goal_plan.RUNNING)
    draft = getattr(reply, "text", "") or ""
    outcome = await stage_acceptance.accept_stage(gateway, state, ctx, stage, draft=draft)
    verdict = str(outcome.get("verdict"))

    if verdict == stage_acceptance.VERDICT_PASS:
        goal_plan.set_stage(
            plan,
            stage_id,
            status=goal_plan.PASSED,
            verdict=verdict,
            evidence=[f"阶段验收通过：{stage.get('title')}"],
        )
        plan["insufficient_rounds"] = 0
        goal_plan.persist(state.recorder, plan)
        if goal_plan.plan_status(plan) == "passed":
            return {"action": "stop", "reason": "all_passed", "status": "passed"}
        return {"action": "continue", "stage": goal_plan.ready_stages(plan)[:1]}

    if verdict == stage_acceptance.VERDICT_BLOCKED:
        goal_plan.set_stage(
            plan,
            stage_id,
            status=goal_plan.BLOCKED,
            verdict=verdict,
            evidence=[f"阶段被阻塞：{stage.get('title')}"],
        )
        goal_plan.persist(state.recorder, plan)
        return {"action": "stop", "reason": "blocked", "status": "blocked"}

    # repair / insufficient：还要再来一轮，但先看预算够不够。
    rounds = int(plan.get("insufficient_rounds") or 0)
    if verdict == stage_acceptance.VERDICT_INSUFFICIENT:
        rounds += 1
        plan["insufficient_rounds"] = rounds
    else:
        plan["insufficient_rounds"] = 0

    if rounds >= MAX_INSUFFICIENT_ROUNDS:
        goal_plan.set_stage(
            plan,
            stage_id,
            status=goal_plan.BLOCKED,
            verdict=verdict,
            evidence=[f"阶段反复拿不到验收证据：{stage.get('title')}"],
        )
        goal_plan.persist(state.recorder, plan)
        return {"action": "stop", "reason": "insufficient_evidence", "status": "blocked"}

    stop_reason = budget_stop(plan, state, ctx)
    if stop_reason:
        goal_plan.set_stage(
            plan,
            stage_id,
            status=goal_plan.REPAIR,
            verdict=verdict,
            evidence=[f"因上限停止：{stop_reason}"],
        )
        goal_plan.persist(state.recorder, plan)
        return {"action": "stop", "reason": stop_reason, "status": "repair"}

    goal_plan.set_stage(
        plan,
        stage_id,
        status=goal_plan.REPAIR,
        verdict=verdict,
        evidence=list(outcome.get("missing") or [])[:6],
    )
    goal_plan.persist(state.recorder, plan)
    return {"action": "continue", "stage": [stage_id], "missing": outcome.get("missing") or []}

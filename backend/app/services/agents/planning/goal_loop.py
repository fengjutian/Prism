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

from app.services.agents.delivery import stage_acceptance
from app.services.agents.models.execution_policy import select_model
from app.services.agents.models.model_eval import evaluate
from app.services.agents.planning import autonomous_plan, goal_plan, goal_plans
from app.services.agents.runtime.run_state import RunState

#: 同一个阶段连续几次「证据不足」就停。两次是上限：
#: 第一次可能只是这一轮没产出证据，第二次还拿不到就不是证据的问题了。
MAX_INSUFFICIENT_ROUNDS = 2

#: 同一个阶段最多补跑几轮。补跑是「再试一次」，不是「一直试」：
#: 超过这个数就停下来，把现场交给人。
MAX_REPAIR_ROUNDS = 3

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
    plan["repair_rounds"] = 0
    return plan


def plan_of(ctx: RunContext) -> dict[str, Any]:
    """取当前运行的计划；没有就返回空字典。"""
    plan = ctx.data.get("goal_plan")
    return plan if isinstance(plan, dict) else {}


def attach(ctx: RunContext, plan: dict[str, Any], state: RunState) -> dict[str, Any]:
    """把计划挂到运行上下文里，并记下这次运行开始时的工具名单。

    工具名单是「权限漂移」的基准：计划是按这批工具做的，
    执行到一半出现名单之外的工具，就说明权限变了。
    """
    ctx.data["goal_plan"] = plan
    names = goal_plan.available_tools(
        getattr(state, "tool_names", None),
        getattr(state, "deferred_specs", None),
    )
    ctx.data["planned_tools"] = list(names)
    plan["planned_tools"] = list(names)
    return plan


def criteria_of(plan: dict[str, Any]) -> list[str]:
    """从计划的阶段里取出验收标准（扁平清单）。

    有阶段时以阶段为准：阶段说没覆盖、扁平清单说覆盖了，是两套口径。
    """
    stages = plan.get("stages") or []
    flattened = [criterion for stage in stages for criterion in (stage.get("criteria") or [])]
    return list(dict.fromkeys(flattened))[:24]


def resume_for_run(state: RunState, ctx: RunContext) -> dict[str, Any] | None:
    """把本会话里还没做完的计划接回来（backlog 232 的跨会话交接）。

    交接过来的计划**保留阶段状态与证据**，只重置运行内的计时与补跑轮次——
    「已经确认的成果」不能因为换了个会话就重新算一遍。

    一次运行只接一次：接回来之后计划就挂在 `ctx` 上，后续轮次继续用它。
    """
    if ctx.data.get("goal_resumed"):
        return None
    recorder = getattr(state, "recorder", None)
    if recorder is None:
        return None
    db = getattr(recorder, "db", None)
    run = getattr(recorder, "run", None)
    if db is None or run is None:
        return None
    row = goal_plans.resumable_for_conversation(db, getattr(run, "conversation_id", None))
    if row is None:
        return None
    plan = dict(row.plan) if isinstance(row.plan, dict) else {}
    if not plan.get("stages"):
        return None
    plan["plan_id"] = row.plan_id
    plan["started_at"] = time.monotonic()
    plan["repair_rounds"] = 0
    plan["insufficient_rounds"] = 0
    attach(ctx, plan, state)
    ctx.data["goal_resumed"] = True
    recorder.event(
        "task.goal_resume",
        plan_id=row.plan_id,
        conversation_id=row.conversation_id,
        stages=len(plan.get("stages") or []),
        passed=row.stage_passed,
        total=row.stage_total,
    )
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
    recovery = stage.get("recovery")
    if recovery and stage.get("status") == goal_plan.REPAIR:
        lines.append("只处理以下缺口，保留已完成成果，不重复外部写入。补做后重新核验所有条件。")
        for step in recovery["steps"]:
            lines.append(f"- {step['criterion']} / {_GUIDES[step['action']]}")
    elif steps:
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

    轮次按**补跑轮次**算（同一个阶段补了几轮），费用按累计 token 算，
    时间按本次运行挂钟时长算。

    为什么轮次不是「总共跑了几轮」：整个运行的总轮次由 harness 的
    `max_turns` 管着，那是运行级的保险丝；这里要管的是**这个阶段
    反复补了几轮**——那是目标级的边界，也是「持续执行但有尽头」的落点。
    """
    limits = plan.get("limits") or {}
    started = plan.get("started_at")
    seconds = max(0.0, time.monotonic() - float(started)) if isinstance(started, int | float) else 0.0
    rounds = int(plan.get("repair_rounds") or 0)
    reason = goal_plan.exceeded(
        limits,
        turns=rounds,
        cost=goal_plan.spent_tokens(state),
        seconds=seconds,
    )
    if reason:
        state.recorder.event(
            "task.goal_stop",
            reason=reason,
            turns=rounds,
            cost=goal_plan.spent_tokens(state),
            seconds=int(seconds),
        )
    return reason


#: 停止原因 → 给用户看的一句话。停在哪儿、为什么停，必须说清楚。
_STOP_NOTICES: dict[str, str] = {
    "blocked": "已停下：当前阶段需要你决定或授权，未继续执行。现场已保留，可以接着说下一步。",
    "insufficient_evidence": "已停下：连续两轮都拿不到这个阶段的验收证据，未继续执行。",
    "no_ready_stage": "已停下：后面的阶段都还卡着，未继续执行。",
    "turns": "已停下：补跑轮次上限已到，未继续执行。现场已保留。",
    "cost": "已停下：本次运行的 token 预算已用尽，未继续执行。现场已保留。",
    "seconds": "已停下：本次运行时长上限已到，未继续执行。现场已保留。",
}


def stop_notice(reason: str) -> str:
    """停止原因对应的一句话。未知原因给个兜底，不吞掉信息。"""
    return _STOP_NOTICES.get(reason, "已停下：本次运行没有继续执行，现场已保留。")


def _budget_decision(
    plan: dict[str, Any],
    state: RunState,
    ctx: RunContext,
    stage_id: str,
    verdict: str,
    *,
    keep_status: bool = False,
) -> dict[str, Any] | None:
    """撞到执行上限时给出停止决定；没撞到返回 None。

    单独抽出来是因为「阶段过了」和「阶段要补做」两条路都要判上限：
    只在补做路径上判的话，费用与时长的上限在顺利推进时根本不会生效。

    ``keep_status=True`` 用于「阶段已经通过」的场景：这时不能把阶段
    改回待补做——它确实过了，只是后面没有预算了。
    """
    reason = budget_stop(plan, state, ctx)
    if not reason:
        return None
    if not keep_status:
        goal_plan.set_stage(
            plan,
            stage_id,
            status=goal_plan.REPAIR,
            verdict=verdict,
            evidence=[f"因上限停止：{reason}"],
        )
    goal_plans.persist(state.recorder, plan)
    return {"action": "stop", "reason": reason, "status": "repair"}


_GUIDES = {
    "verify_files": "查找产物记录并复核文件路径和内容，缺失时再补齐",
    "run_tests": "执行测试并保留成功回执",
    "run_build": "执行构建并保留成功回执",
    "fix_tests": "检查失败日志，修复后重新测试",
    "fix_build": "检查构建错误，修复后重新构建",
    "collect": "补充可核验的工具记录或来源",
    "alternate": "先核对已有结果，改用其他获准的只读方式取证，仍不确定则请求人工复核",
}


def _replan(stage: dict[str, Any], outcome: dict[str, Any]) -> dict[str, Any]:
    previous = stage.get("recovery") or {}
    prior = previous.get("steps", [])
    steps = []
    for index, text in enumerate(stage.get("criteria", []), 1):
        if index in outcome["covered"]:
            continue
        missing = [k for k, refs in outcome["proof"].get(str(index), {}).items() if not refs]
        for kind in missing or ["general"]:
            if kind == "files":
                action = "verify_files"
            elif kind == "general":
                action = "collect"
            else:
                action = ("fix_" if kind in outcome["failed_checks"] else "run_") + kind
            steps.append({"criterion": text, "action": action})
    if not steps:
        steps = [{"criterion": text, "action": "collect"} for text in stage["criteria"]]
    repeated = steps == prior
    if repeated:
        steps = [{**step, "action": "alternate"} for step in steps]
    return {"revision": previous.get("revision", 0) + 1, "steps": steps, "missing": outcome["missing"][:6]}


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
        goal_plans.persist(state.recorder, plan)
        return {"action": "stop", "reason": reason, "status": status}

    stage_id = str(stage.get("id"))
    goal_plan.set_stage(plan, stage_id, status=goal_plan.RUNNING)
    draft = getattr(reply, "text", "") or ""
    outcome = await stage_acceptance.accept_stage(gateway, state, ctx, stage, draft=draft)
    verdict = str(outcome.get("verdict"))
    stage["proof"] = outcome.get("proof", {})

    if verdict == stage_acceptance.VERDICT_PASS:
        stage.pop("recovery", None)
        goal_plan.set_stage(
            plan,
            stage_id,
            status=goal_plan.PASSED,
            verdict=verdict,
            evidence=[
                f"{index}/{kind}/{ref}"
                for index, proof in stage["proof"].items()
                for kind, refs in proof.items()
                for ref in refs
            ],
        )
        plan["insufficient_rounds"] = 0
        goal_plans.persist(state.recorder, plan)
        if goal_plan.plan_status(plan) == "passed":
            return {"action": "stop", "reason": "all_passed", "status": "passed"}
        # 阶段过了但预算已经见底：照样要停下来问人，不能「顺手把下一个也做了」。
        budget = _budget_decision(plan, state, ctx, stage_id, verdict, keep_status=True)
        if budget:
            return budget
        return {"action": "continue", "stage": goal_plan.ready_stages(plan)[:1]}

    if verdict == stage_acceptance.VERDICT_BLOCKED:
        goal_plan.set_stage(
            plan,
            stage_id,
            status=goal_plan.BLOCKED,
            verdict=verdict,
            evidence=[f"阶段被阻塞：{stage.get('title')}"],
        )
        goal_plans.persist(state.recorder, plan)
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
        goal_plans.persist(state.recorder, plan)
        return {"action": "stop", "reason": "insufficient_evidence", "status": "blocked"}

    # 补跑轮次 +1 再判上限：接下来这一轮就是第 N+1 次补跑。
    plan["repair_rounds"] = int(plan.get("repair_rounds") or 0) + 1
    budget = _budget_decision(plan, state, ctx, stage_id, verdict)
    if budget:
        return budget

    goal_plan.set_stage(
        plan,
        stage_id,
        status=goal_plan.REPAIR,
        verdict=verdict,
        note="; ".join(outcome.get("missing") or []),
    )
    stage["recovery"] = _replan(stage, outcome)
    state.recorder.event(
        "task.stage_replan",
        stage=stage_id,
        revision=stage["recovery"]["revision"],
        actions=[s["action"] for s in stage["recovery"]["steps"]],
    )
    goal_plans.persist(state.recorder, plan)
    return {"action": "continue", "stage": [stage_id], "missing": outcome.get("missing") or []}

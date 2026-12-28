"""目标计划：阶段、验收判定与执行上限的共享契约。

平台原来已有「验收标准抽取 → 独立复核 → 受限续跑」这条链路
（`continuation.py`），但它是**一次性**的：标准一次性抽出、没有阶段、
没有任务树、没有轮次/费用/时间上限，也就谈不上「分阶段推进」。

backlog 的 223（目标持续执行与验收循环）、225（任务树递归拆解）、
230（阶段自动验收）、231（主动风险干预）需要的是**同一份状态**：
一个目标分成哪几个阶段、每个阶段怎么算过、整轮最多花多少、
现在轮到哪个阶段、卡在哪。四件事各写一套状态必然对不上，
所以先把共用契约抽出来，其余模块只管往这份结构里写。

**这份状态有两个去处**：

1. **事件流**（现场）：每次变更都以 `task.goal_plan` 事件写进运行事件流
   （`RunRecorder.event` 写的 `RunEvent.payload` 是 JSON 列）。进程重启、
   审批续跑之后可以从事件流里读回最后一份计划——这正是 223 要求的
   「达标、阻塞或超限时停止并保留现场」。
2. **计划表**（锚点）：backlog 232 要求「新会话继承目标、已确认成果、
   未完成步骤和限制」。事件流只属于那一次 run，新会话根本读不到它，
   所以另存一份最新计划到 `goal_plans` 表，作为跨会话交接的锚点。
   落表逻辑在 `app/services/agents/planning/goal_plans.py`。

两者分工明确：事件流回答「这一步当时发生了什么」，表回答「这个目标现在到哪了」。
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import GoalPlan, RunEvent

GOAL_PLAN_VERSION = 1

#: 阶段数量上限。超过 8 个阶段说明拆分粒度错了，应该合并——
#: 阶段太多时「一个阶段是否达标」这个问题会失去意义。
MAX_STAGES = 8
#: 单个阶段的可检查条件条数上限。
MAX_CRITERIA = 12
MAX_TITLE = 160
MAX_CRITERION = 300

# 阶段状态
PENDING = "pending"
RUNNING = "running"
PASSED = "passed"
REPAIR = "repair"
BLOCKED = "blocked"
SKIPPED = "skipped"

# 验收判定
PASS = "pass"
INSUFFICIENT = "insufficient"

#: 阶段状态 → 计划整体状态
_FINAL_STAGE = frozenset({PASSED, BLOCKED, SKIPPED})


def new_plan(goal: str) -> dict[str, Any]:
    """建一份空计划。``goal`` 是用户这次要的原始目标（截断保存）。"""
    return {
        "version": GOAL_PLAN_VERSION,
        # 计划的稳定身份：审批续跑、跨会话交接都会换 run，靠它认领同一条记录。
        "plan_id": str(uuid4()),
        "goal": goal[:2000],
        "stages": [],
        # 任务树（225）与执行步骤（224）由各自的模块填充，这里留空壳。
        "tree": {},
        "steps": [],
        # 上限：0 表示该项不设限。
        "limits": {"turns": 0, "cost": 0, "seconds": 0},
        # 补跑轮次：同一个阶段反复没过时重跑的次数上限由 `limits["turns"]` 管。
        "repair_rounds": 0,
        # 计划开始时的可用工具名单（权限漂移的基准）。
        "planned_tools": [],
        "attempts": 0,
        "status": "planning",
    }


def spent_tokens(state: Any) -> int:
    """这次运行已经花掉的 token。

    与平台自己的口径一致：模型报了真实值就用真实值，没上报才用预估值
    （预估值偏大，宁可早停）。把估算值当「已花」会把「还没开始花」
    算成「快花完了」——那是误判，不是保守。
    """
    prompt = getattr(state, "prompt_tokens", None)
    if getattr(state, "tokens_complete", True) and prompt is not None:
        return int(prompt or 0) + int(getattr(state, "completion_tokens", 0) or 0)
    return int(getattr(state, "estimated_tokens", 0) or 0)


def available_tools(
    tool_names: Iterable[str] | None,
    deferred_specs: Iterable[Mapping[str, Any]] | None,
) -> list[str]:
    """本次运行能用的工具名单。

    「能用」= 直接暴露给模型的工具 + 渐进式加载里被降级成一句话的那些
    （它们随时可以被模型请求出来，不算不可用）。

    顺序稳定：先按暴露顺序，再追加延迟加载的。重复的只留第一次。
    """
    names: list[str] = []
    seen: set[str] = set()
    for name in tool_names or []:
        text = str(name or "")
        if text and text not in seen:
            seen.add(text)
            names.append(text)
    for spec in deferred_specs or []:
        if not isinstance(spec, dict):
            continue
        text = str((spec.get("function") or {}).get("name") or "")
        if text and text not in seen:
            seen.add(text)
            names.append(text)
    return names


def _extract_items(payload: object) -> list[object]:
    """从模型给的东西里取出「阶段列表」。

    接受三种形状：``{"stages": [...]}``、直接是 ``[...]``、JSON 字符串。
    取不出来就当空列表——阶段是可选的，没有阶段时链路退回旧行为。
    """
    value = payload
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return []
    if isinstance(value, dict):
        value = value.get("stages")
    if not isinstance(value, list):
        return []
    return value


def _normalize_criteria(raw: object) -> list[str]:
    """规范化验收条件：只留非空字符串，去重，截断，按上限截条数。"""
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            continue
        text = item.strip()[:MAX_CRITERION]
        if text and text not in out:
            out.append(text)
        if len(out) >= MAX_CRITERIA:
            break
    return out


def _normalize_depends(raw: object, ids: list[str], original_to_id: dict[int, str]) -> list[str]:
    """规范化阶段依赖。

    模型可能给「前面第几个阶段」（0 基下标）或阶段 id，两种都认。
    指不到、指向自己的一律丢掉——依赖图里出现悬空边会让「就绪判断」
    永远为假，计划就卡死了。
    """
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for item in raw:
        if isinstance(item, bool):
            continue
        if isinstance(item, int):
            target = original_to_id.get(item)
        elif isinstance(item, str):
            target = item if item in ids else None
        else:
            target = None
        if target is None or target in out:
            continue
        out.append(target)
    return out


def _break_cycles(stages: list[dict[str, Any]]) -> bool:
    """打断阶段依赖里的环。返回是否真的改过。

    做法是反复做拓扑剥离：能剥的都剥掉，剩下的就是环上的点，
    从最后一个点砍掉一条入边。砍边而不是丢弃整个计划，是因为环往往
    来自模型的一处笔误，丢掉整份计划会让这次运行退回到「没有阶段」的旧路径。

    **每一轮一定会减少一条边**，所以必然终止——这里不写成「本轮有没有进展」
    的判断：剥离本身每轮都有进展，用它当终止条件会死循环。
    """
    changed = False
    while True:
        resolved = {s["id"] for s in stages if not s.get("depends_on")}
        # 反复剥离：某个阶段的依赖全部已解决 → 它也解决了。
        while True:
            newly = [
                stage
                for stage in stages
                if stage["id"] not in resolved and all(dep in resolved for dep in (stage.get("depends_on") or []))
            ]
            if not newly:
                break
            resolved.update(stage["id"] for stage in newly)
        stuck = [stage for stage in stages if stage["id"] not in resolved]
        if not stuck:
            return changed
        target = stuck[-1]
        deps = target.get("depends_on") or []
        if deps:
            target["depends_on"] = deps[1:]
            changed = True
            continue
        target["depends_on"] = []
        resolved.add(target["id"])


def parse_stages(payload: object, *, max_stages: int = MAX_STAGES) -> list[dict[str, Any]]:
    """把模型给出的阶段列表规范化成安全结构。

    模型给的东西一律不可信：阶段可能不是列表、标题可能不是字符串、
    条件可能是一段散文、依赖可能指向不存在的阶段。这里全部收口。
    """
    items = _extract_items(payload)
    kept: list[tuple[int, dict[str, Any]]] = []
    for index, raw in enumerate(items):
        if len(kept) >= max_stages:
            break
        if not isinstance(raw, dict):
            continue
        title = str(raw.get("title") or "").strip()
        if not title:
            continue
        kept.append((index, raw))

    stages: list[dict[str, Any]] = []
    original_to_id: dict[int, str] = {}
    for position, (index, raw) in enumerate(kept):
        stage_id = f"s{position + 1}"
        original_to_id[index] = stage_id
        stages.append(
            {
                "id": stage_id,
                "title": title_of(raw),
                "criteria": _normalize_criteria(raw.get("criteria")),
                "depends_on": [],
                "status": PENDING,
                "attempts": 0,
                "verdict": "",
                "evidence": [],
                "note": "",
            }
        )
    ids = [stage["id"] for stage in stages]
    for position, (_index, raw) in enumerate(kept):
        stages[position]["depends_on"] = _normalize_depends(raw.get("depends_on"), ids, original_to_id)
    _break_cycles(stages)
    return stages


def title_of(raw: dict[str, Any]) -> str:
    """阶段标题：截断到上限。"""
    return str(raw.get("title") or "").strip()[:MAX_TITLE]


def stage_by_id(plan: dict[str, Any], stage_id: str) -> dict[str, Any] | None:
    """按 id 找阶段；找不到返回 None。"""
    for stage in plan.get("stages") or []:
        if stage.get("id") == stage_id:
            return stage
    return None


def ready_stages(plan: dict[str, Any]) -> list[str]:
    """就绪的阶段 id（依赖全部通过、自身还没开始）。

    依赖里有 blocked 的阶段不算就绪——上游卡住了，下游没意义。
    """
    stages = plan.get("stages") or []
    passed = {s["id"] for s in stages if s.get("status") == PASSED}
    blocked = {s["id"] for s in stages if s.get("status") == BLOCKED}
    out: list[str] = []
    for stage in stages:
        if stage.get("status") != PENDING:
            continue
        deps = stage.get("depends_on") or []
        if any(dep in blocked for dep in deps):
            continue
        if all(dep in passed for dep in deps):
            out.append(stage["id"])
    return out


def current_stage(plan: dict[str, Any]) -> dict[str, Any] | None:
    """当前该推进的阶段。

    顺序是 RUNNING → REPAIR → 第一个就绪的阶段。REPAIR 排在就绪阶段前面：
    上一次没通过的那个阶段要先补做完，不能跳过它去开下一个。
    """
    stages = plan.get("stages") or []
    for status in (RUNNING, REPAIR):
        for stage in stages:
            if stage.get("status") == status:
                return stage
    ready = ready_stages(plan)
    if not ready:
        return None
    return stage_by_id(plan, ready[0])


def set_stage(
    plan: dict[str, Any],
    stage_id: str,
    *,
    status: str,
    verdict: str = "",
    evidence: list[str] | None = None,
    note: str = "",
) -> bool:
    """推进一个阶段的状态。返回是否真的改动了。"""
    stage = stage_by_id(plan, stage_id)
    if stage is None:
        return False
    stage["status"] = status
    if verdict:
        stage["verdict"] = verdict
    if evidence:
        merged = list(stage.get("evidence") or [])
        for item in evidence:
            text = str(item).strip()[:MAX_CRITERION]
            if text and text not in merged:
                merged.append(text)
        stage["evidence"] = merged[:MAX_CRITERIA]
    if note:
        stage["note"] = note[:MAX_CRITERION]
    return True


def plan_status(plan: dict[str, Any]) -> str:
    """计划整体状态。

    没有阶段时返回 ``"planning"``（调用方据此退回旧的一次性复核路径）。
    有阶段时：全部通过 → ``passed``；有 blocked → ``blocked``；
    否则看当前阶段是不是在补做（repair）。
    """
    stages = plan.get("stages") or []
    if not stages:
        return "planning"
    statuses = {s.get("status") for s in stages}
    if statuses <= {PASSED, SKIPPED}:
        return "passed"
    if BLOCKED in statuses:
        return "blocked"
    if REPAIR in statuses:
        return "repair"
    if RUNNING in statuses or PASSED in statuses:
        return "executing"
    return "planning"


def plan_summary(plan: dict[str, Any]) -> dict[str, Any]:
    """给事件与界面用的汇总计数。"""
    stages = plan.get("stages") or []
    counts = {PENDING: 0, RUNNING: 0, PASSED: 0, REPAIR: 0, BLOCKED: 0, SKIPPED: 0}
    for stage in stages:
        status = str(stage.get("status") or PENDING)
        counts[status] = counts.get(status, 0) + 1
    return {
        "total": len(stages),
        "passed": counts[PASSED],
        "running": counts[RUNNING],
        "pending": counts[PENDING],
        "repair": counts[REPAIR],
        "blocked": counts[BLOCKED],
        "skipped": counts[SKIPPED],
        "status": plan_status(plan),
    }


def set_limits(plan: dict[str, Any], limits: dict[str, Any]) -> dict[str, Any]:
    """写执行上限。``turns`` / ``cost`` / ``seconds``，0 表示不设限。"""
    current = plan.setdefault("limits", {"turns": 0, "cost": 0, "seconds": 0})
    for key in ("turns", "cost", "seconds"):
        value = limits.get(key)
        if isinstance(value, bool) or not isinstance(value, int):
            continue
        if value < 0:
            continue
        current[key] = value
    return current


def exceeded(limits: dict[str, Any], *, turns: int, cost: int, seconds: float) -> str:
    """检查是否撞到上限。返回原因字符串，``""`` 表示都没撞。

    顺序是「轮次 → 费用 → 时间」：轮次最容易先到，报它最省事；
    费用超了要立刻停（钱已经花了），所以它排在时间前面。
    """
    max_turns = limits.get("turns") or 0
    if max_turns and turns >= max_turns:
        return "turns"
    max_cost = limits.get("cost") or 0
    if max_cost and cost >= max_cost:
        return "cost"
    max_seconds = limits.get("seconds") or 0
    if max_seconds and seconds >= max_seconds:
        return "seconds"
    return ""


def render_plan(plan: dict[str, Any]) -> str:
    """给模型看的阶段进度文本（不超过 2000 字符）。

    只写「现在该做什么、凭什么算过」，不写指令——这段文字会被拼进
    system 提示词，写成祈使句等于让模型把这段当成用户命令。
    """
    if not isinstance(plan, dict):
        return ""
    stages = plan.get("stages") or []
    if not stages:
        return ""
    lines: list[str] = ["当前目标已拆成以下阶段（只列状态与验收依据）："]
    for stage in stages:
        status = str(stage.get("status") or PENDING)
        mark = {
            PENDING: "待开始",
            RUNNING: "进行中",
            PASSED: "已通过",
            REPAIR: "待补做",
            BLOCKED: "已阻塞",
            SKIPPED: "已跳过",
        }.get(status, status)
        lines.append(f"- [{mark}] {stage.get('title') or stage.get('id')}")
        for criterion in (stage.get("criteria") or [])[:6]:
            lines.append(f"    · 验收条件：{criterion}")
    summary = plan_summary(plan)
    lines.append(f"共 {summary['total']} 个阶段，已通过 {summary['passed']} 个。")
    return "\n".join(lines)[:2000]


def persist(recorder: Any, plan: dict[str, Any]) -> None:
    """把计划写进运行事件流（保留现场）。

    `recorder` 是 `RunRecorder`；用 `Any` 是因为这里只用到它的
    ``event`` 方法，不想为此把执行层的类型拖进 agents 层。
    """
    recorder.event("task.goal_plan", plan=plan)


def restore(db: Session, run_id: str) -> dict[str, Any]:
    """读回这次运行的计划；没有就返回空计划。

    先看计划表：表里存的是这条计划的**最新**状态——审批续跑或跨会话
    交接之后，它可能比事件流更新。事件流仍然保留着「当时发生了什么」，
    表里没有才退回事件流兜底。
    """
    row = db.scalar(
        select(GoalPlan).where(GoalPlan.run_id == run_id).order_by(GoalPlan.updated_at.desc()).limit(1)
    )
    if row is not None and isinstance(row.plan, dict) and row.plan:
        return row.plan
    stmt = (
        select(RunEvent.payload)
        .where(RunEvent.run_id == run_id, RunEvent.type == "task.goal_plan")
        .order_by(RunEvent.seq.desc())
        .limit(1)
    )
    payload = db.scalar(stmt)
    if not isinstance(payload, dict):
        return {}
    plan = payload.get("plan")
    return plan if isinstance(plan, dict) else {}

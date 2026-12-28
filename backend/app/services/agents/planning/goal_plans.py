"""目标计划的持久化与跨会话交接。

**为什么事件流不够**：计划每次变更都以 `task.goal_plan` 事件写进运行事件流，
那是「现场」——留痕清楚，但只属于那一次 run。backlog 232 要的是「新会话继承
目标、已确认成果、未完成步骤和限制」：新会话连旧 run 的事件都读不到，
更谈不上「继续」。

所以这里另存一份最新计划，作为**交接的锚点**：

- `plan_id` 是计划的稳定身份（相当于「一次持续任务的线程 id」）：
  审批续跑、跨会话交接都会换 run，但计划本身是同一条，靠它认领；
- `conversation_id` 是计划当前归属的会话，交接后指向新会话；
- 事件流照旧保留——它回答「这一步当时发生了什么」，表回答「这个目标现在到哪了」。

**这是「同一目标的持续记录」，不是「跨会话的长期记忆」**：两者的区别是
「同一个目标换个会话继续」和「把信息带到所有未来的会话」。后者是 300
（能力成长面板）的事，不在这里。
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import GoalPlan, Run
from app.services.agents.planning import goal_plan

#: 计划结束的终态：到了这个状态就不再需要交接。
FINAL_STATUSES = frozenset({"passed"})

#: 任务树里表示「这一步已经做完」的状态。
_DONE_TASK_STATUSES = frozenset({"done"})


def persist(recorder: Any, plan: dict[str, Any]) -> None:
    """写计划：事件流留痕，计划表记当前状态。

    `recorder` 是 `RunRecorder`。它没有数据库会话时（例如单元测试里的
    假 recorder）只写事件——事件流才是必须的，计划表是补充。
    """
    goal_plan.persist(recorder, plan)
    db = getattr(recorder, "db", None)
    if db is None:
        return
    record(db, getattr(recorder, "run", None), plan)


def plan_identity(plan: dict[str, Any]) -> str:
    """计划的稳定身份；没有就补一个并写回计划本体。

    写回本体是关键：身份要跟着计划一起流转，跨 run 认领同一条记录靠它。
    """
    identity = str(plan.get("plan_id") or "").strip()
    if not identity:
        identity = str(uuid4())
        plan["plan_id"] = identity
    return identity


def record(db: Session, run: Run | None, plan: dict[str, Any]) -> GoalPlan:
    """把计划写进表（按 `plan_id` 认领同一条记录）。

    事件流负责留痕，这里负责「现在到哪了」。同一次运行的多次变更会更新
    同一条记录，不会堆出一串历史行——历史在事件流里。
    """
    identity = plan_identity(plan)
    row = db.scalar(select(GoalPlan).where(GoalPlan.plan_id == identity))
    if row is None:
        row = GoalPlan(plan_id=identity)
        db.add(row)
    summary = goal_plan.plan_summary(plan)
    row.goal = str(plan.get("goal") or "")[:2000]
    row.status = str(summary.get("status") or "planning")
    row.plan = plan
    row.stage_total = int(summary.get("total") or 0)
    row.stage_passed = int(summary.get("passed") or 0)
    if run is not None:
        row.run_id = run.id
        row.agent_id = run.agent_id
        conversation_id = run.conversation_id
        if conversation_id and row.conversation_id is None:
            # 第一次有归属的会话就是它的出身。
            row.conversation_id = conversation_id
            row.origin_conversation_id = conversation_id
    return row


def find(db: Session, plan_id: str) -> GoalPlan | None:
    """按 `plan_id` 找计划。"""
    identity = str(plan_id or "").strip()
    if not identity:
        return None
    return db.scalar(select(GoalPlan).where(GoalPlan.plan_id == identity))


def resumable_for_conversation(db: Session, conversation_id: str | None) -> GoalPlan | None:
    """这个会话下还没做完、可以接着做的计划。

    「没做完」= 有阶段且没到终态。只有空壳计划（阶段数为 0）说明规划本身
    没成功，留着它只会让新会话去继承一个空计划。
    """
    if not conversation_id:
        return None
    stmt = (
        select(GoalPlan)
        .where(GoalPlan.conversation_id == conversation_id)
        .order_by(GoalPlan.updated_at.desc(), GoalPlan.created_at.desc())
        .limit(8)
    )
    for row in db.scalars(stmt):
        if row.stage_total > 0 and row.status not in FINAL_STATUSES:
            return row
    return None


def _pending_tasks(node: Any, out: list[dict[str, Any]]) -> None:
    """把任务树里还没做完的节点收集出来。"""
    if not isinstance(node, dict):
        return
    children = node.get("children")
    if isinstance(children, list):
        for child in children:
            _pending_tasks(child, out)
    status = str(node.get("status") or "pending")
    if status in _DONE_TASK_STATUSES:
        return
    title = str(node.get("title") or "")
    if not title:
        return
    out.append(
        {
            "id": str(node.get("id") or ""),
            "title": title,
            "status": status,
            "criteria": [str(item) for item in (node.get("criteria") or [])][:12],
        }
    )


def split_progress(
    plan: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """把计划拆成 (已确认成果, 未完成阶段, 未完成任务树节点)。

    「已确认」= 通过或跳过的阶段——它们带证据，新会话据此**不要重复写入**。
    """
    stages = [item for item in (plan.get("stages") or []) if isinstance(item, dict)]
    done = {goal_plan.PASSED, goal_plan.SKIPPED}
    confirmed = [
        {
            "stage_id": str(stage.get("id") or ""),
            "title": str(stage.get("title") or ""),
            "verdict": str(stage.get("verdict") or ""),
            "evidence": [str(item) for item in (stage.get("evidence") or [])][:12],
        }
        for stage in stages
        if str(stage.get("status") or "") in done
    ]
    remaining = [
        {
            "stage_id": str(stage.get("id") or ""),
            "title": str(stage.get("title") or ""),
            "status": str(stage.get("status") or goal_plan.PENDING),
            "criteria": [str(item) for item in (stage.get("criteria") or [])][:12],
            "depends_on": [str(item) for item in (stage.get("depends_on") or [])],
        }
        for stage in stages
        if str(stage.get("status") or "") not in done
    ]
    pending_tasks: list[dict[str, Any]] = []
    _pending_tasks(plan.get("tree"), pending_tasks)
    return confirmed, remaining, pending_tasks[:40]


def handoff_context(plan: dict[str, Any]) -> dict[str, Any]:
    """交接上下文（从计划本体算，不需要表）。

    摆给模型看的就是它：目标、已确认的成果、没做完的步骤、限制。
    """
    confirmed, remaining, pending_tasks = split_progress(plan)
    raw_limits = plan.get("limits")
    limits = raw_limits if isinstance(raw_limits, dict) else {}
    current = goal_plan.current_stage(plan)
    return {
        "goal": str(plan.get("goal") or ""),
        "confirmed": confirmed,
        "remaining": remaining,
        "remaining_tasks": pending_tasks,
        "limits": {key: int(limits.get(key) or 0) for key in ("turns", "cost", "seconds")},
        "next_stage": {
            "stage_id": str(current.get("id") or ""),
            "title": str(current.get("title") or ""),
            "status": str(current.get("status") or goal_plan.PENDING),
        }
        if current
        else None,
    }


def handoff_package(row: GoalPlan) -> dict[str, Any]:
    """交接包：目标、已确认成果、未完成步骤、限制。

    对应 backlog 232 的四件事：新会话继承它们，接着做剩下的，
    并且**不重复已经完成的写入**——已确认成果带在包里。
    """
    plan = row.plan if isinstance(row.plan, dict) else {}
    context = handoff_context(plan)
    return {
        "plan_id": row.plan_id,
        "goal": row.goal,
        "status": row.status,
        **context,
        "origin_conversation_id": row.origin_conversation_id,
        "conversation_id": row.conversation_id,
        "handoffs": int(row.handoffs or 0),
    }


def handoff(db: Session, row: GoalPlan, target_conversation_id: str) -> dict[str, Any]:
    """把计划交给另一个会话，并返回交接包。

    调用方负责校验目标会话的可见性——这里只管改归属。
    """
    previous = row.conversation_id
    row.handoff_from = previous
    row.conversation_id = target_conversation_id
    row.handoffs = int(row.handoffs or 0) + 1
    package = handoff_package(row)
    package["from_conversation_id"] = previous
    package["to_conversation_id"] = target_conversation_id
    return package

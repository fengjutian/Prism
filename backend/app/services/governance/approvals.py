"""人工审批（HITL）：工具调用的"暂停点"与串行审批链。

当某个工具被标记为 `requires_approval`，或它引用了审批链时，运行会在
**执行之前**停下：

1. 网关落一条 `pending` 的 `ToolApproval`（含工具名与参数），不执行工具；
2. 运行时把当前消息列表存成检查点，run 置为 `waiting_approval`；
3. 每一级审批通过后写一条 `ToolApprovalDecision`：
   - 不是最后一级 → 停留在 `pending`，等待下一级；
   - 最后一级 → 执行该工具、把结果回灌，从检查点**续跑同一个 run**；
4. 任一级拒绝 → 不执行，把"被拒绝"作为工具结果回灌，让模型自行收尾；
5. 超过 `APPROVAL_TTL_SECONDS` 未处理 → 自动 `expired`，运行失败并留审计。

这么设计的好处是"暂停"不依赖进程存活：检查点在数据库里，重启后审批仍然有效。
审批链在实例创建时**快照**到 `ToolApproval.steps`，所以流程后来被改或删，
不会改变已经在等审批的那一次调用。
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.security import Principal
from app.db.result import affected_rows
from app.db.session import SessionLocal
from app.models.entities import (
    ApprovalFlow,
    ApprovalFlowStep,
    Run,
    RunEvent,
    ToolApproval,
    ToolApprovalDecision,
    now_utc,
)
from app.services.audit.service import AuditService
from app.services.execution.code_mode_snapshot import release_snapshot
from app.services.execution.runs import STATUS_FAILED, STATUS_WAITING_APPROVAL

logger = logging.getLogger(__name__)

APPROVAL_PENDING = "pending"
APPROVAL_APPROVED = "approved"
APPROVAL_REJECTED = "rejected"
APPROVAL_EXPIRED = "expired"

DECISION_APPROVED = "approved"
DECISION_REJECTED = "rejected"
DECISION_EXPIRED = "expired"

SWEEPER_ACTOR = "system:approval-sweeper"

# 运行时看到这个状态就停下来等审批
STATUS_PENDING_APPROVAL = "pending_approval"

DEFAULT_STEP_TITLE = "人工审批"


class ApprovalRequired(Exception):
    """运行需要停下来等待人工审批。

    不是错误：调用方应当保留现场（检查点已由运行时写好），
    把 approval_id 返回给客户端，而不是当作失败处理。
    """

    def __init__(self, *, run_id: str, approval_id: str, tool_name: str, iteration: int) -> None:
        super().__init__(f"tool {tool_name} requires human approval")
        self.run_id = run_id
        self.approval_id = approval_id
        self.tool_name = tool_name
        self.iteration = iteration


def default_steps() -> list[dict]:
    """没有引用流程时的单步审批——与旧行为完全一致。"""
    return [
        {
            "seq": 1,
            "title": DEFAULT_STEP_TITLE,
            "required_roles": [],
            "required_user_ids": [],
        }
    ]


def snapshot_steps(db: Session, flow_id: str | None) -> list[dict]:
    """把流程的当前步骤复制成可独立判定的快照。"""
    if not flow_id:
        return default_steps()
    flow = db.get(ApprovalFlow, flow_id)
    if flow is None or not flow.enabled:
        # 引用了一个已删除/停用的流程：按单步处理，而不是无审批放行。
        logger.warning("approval flow missing or disabled, falling back to single step")
        return default_steps()
    rows = db.scalars(
        select(ApprovalFlowStep).where(ApprovalFlowStep.flow_id == flow_id).order_by(ApprovalFlowStep.seq)
    ).all()
    if not rows:
        return default_steps()
    return [
        {
            "seq": row.seq,
            "title": row.title or DEFAULT_STEP_TITLE,
            "required_roles": list(row.required_roles or []),
            "required_user_ids": list(row.required_user_ids or []),
        }
        for row in rows
    ]


def expiry_from_now() -> datetime | None:
    ttl = float(settings.approval_ttl_seconds)
    if ttl <= 0:
        return None
    return now_utc() + timedelta(seconds=ttl)


def steps_of(approval: ToolApproval) -> list[dict]:
    steps = approval.steps or []
    return steps or default_steps()


def current_step(approval: ToolApproval) -> tuple[int, dict]:
    steps = steps_of(approval)
    index = min(max(int(approval.current_step or 0), 0), len(steps) - 1)
    return index, steps[index]


def pending_info(approval: ToolApproval) -> dict:
    """暂停响应用的步骤信息（HTTP 202 的 body）。"""
    index, step = current_step(approval)
    return {
        "step": int(step.get("seq") or index + 1),
        "total_steps": len(steps_of(approval)),
        "step_title": step.get("title") or None,
        "expires_at": approval.expires_at,
    }


def _step_allowed(step: dict, principal: Principal) -> bool:
    if principal.platform_admin:
        return True
    roles = step.get("required_roles") or []
    users = step.get("required_user_ids") or []
    if not roles and not users:
        return True
    if roles and principal.role in roles:
        return True
    return bool(users and principal.user_id and principal.user_id in users)


def _guard(approval: ToolApproval, principal: Principal) -> tuple[int, dict]:
    index, step = current_step(approval)
    if not _step_allowed(step, principal):
        raise AppError(
            ErrorCode.FORBIDDEN,
            f"当前步骤「{step.get('title') or DEFAULT_STEP_TITLE}」不允许你来审批",
            status_code=403,
            details={
                "step": step.get("seq"),
                "required_roles": step.get("required_roles") or [],
                "required_user_ids": step.get("required_user_ids") or [],
            },
        )
    return index, step


def approve_step(
    db: Session,
    approval: ToolApproval,
    *,
    principal: Principal,
    actor: str,
    comment: str | None,
) -> bool:
    """批准当前步骤。返回 True 表示这是最后一步，可以执行工具并续跑。

    **不提交**：由调用方决定事务边界（端点先提交，再执行工具）。
    """
    index, step = _guard(approval, principal)
    steps = steps_of(approval)
    last = index >= len(steps) - 1

    values: dict = {
        "decided_by": actor,
        "decided_at": now_utc(),
    }
    if last:
        values["status"] = APPROVAL_APPROVED
        values["reason"] = comment
    else:
        values["current_step"] = index + 1

    result = db.execute(
        update(ToolApproval)
        .where(
            ToolApproval.id == approval.id,
            ToolApproval.status == APPROVAL_PENDING,
            ToolApproval.current_step == index,
        )
        .values(**values)
        .execution_options(synchronize_session=False)
    )
    if affected_rows(result) == 0:
        raise AppError(ErrorCode.CONFLICT, "该审批已被处理", status_code=409)

    db.add(
        ToolApprovalDecision(
            approval_id=approval.id,
            step=int(step.get("seq") or index + 1),
            actor=actor,
            decision=DECISION_APPROVED,
            comment=comment,
        )
    )
    AuditService(db).record(
        action="tool.approval.step_approved",
        actor=actor,
        resource=f"tool:{approval.tool_name}",
        decision="allow",
        reason="审批通过" if last else f"审批通过第 {index + 1}/{len(steps)} 步",
        detail={
            "run_id": approval.run_id,
            "approval_id": approval.id,
            "step": step.get("seq"),
            "total_steps": len(steps),
            "final": last,
            "platform_admin": principal.platform_admin,
        },
    )
    db.refresh(approval)
    return last


def reject_approval(
    db: Session,
    approval: ToolApproval,
    *,
    principal: Principal,
    actor: str,
    reason: str | None,
) -> None:
    """任一步拒绝都会终止整条审批链。"""
    index, step = _guard(approval, principal)
    result = db.execute(
        update(ToolApproval)
        .where(
            ToolApproval.id == approval.id,
            ToolApproval.status == APPROVAL_PENDING,
        )
        .values(
            status=APPROVAL_REJECTED,
            decided_by=actor,
            reason=reason,
            decided_at=now_utc(),
        )
        .execution_options(synchronize_session=False)
    )
    if affected_rows(result) == 0:
        raise AppError(ErrorCode.CONFLICT, "该审批已被处理", status_code=409)

    db.add(
        ToolApprovalDecision(
            approval_id=approval.id,
            step=int(step.get("seq") or index + 1),
            actor=actor,
            decision=DECISION_REJECTED,
            comment=reason,
        )
    )
    AuditService(db).record(
        action="tool.approval.rejected",
        actor=actor,
        resource=f"tool:{approval.tool_name}",
        decision="deny",
        reason=reason or "人工拒绝",
        detail={
            "run_id": approval.run_id,
            "approval_id": approval.id,
            "step": step.get("seq"),
            "total_steps": len(steps_of(approval)),
        },
    )
    db.refresh(approval)


def expire_overdue(db: Session, limit: int = 50) -> int:
    """把超时的待审批标记为 expired，并终止对应运行。

    超时是**拒绝**不是删除：记录保留，运行失败可追溯；不调用模型收尾，
    因为没人在等结果，多一次模型调用只是烧钱。
    """
    now = now_utc()
    rows = db.scalars(
        select(ToolApproval)
        .where(
            ToolApproval.status == APPROVAL_PENDING,
            ToolApproval.expires_at.is_not(None),
            ToolApproval.expires_at < now,
        )
        .order_by(ToolApproval.expires_at)
        .limit(max(1, limit))
    ).all()
    if not rows:
        return 0

    expired = 0
    for approval in rows:
        result = db.execute(
            update(ToolApproval)
            .where(
                ToolApproval.id == approval.id,
                ToolApproval.status == APPROVAL_PENDING,
            )
            .values(
                status=APPROVAL_EXPIRED,
                decided_by=SWEEPER_ACTOR,
                reason="审批超时，自动拒绝",
                decided_at=now,
            )
            .execution_options(synchronize_session=False)
        )
        if affected_rows(result) == 0:
            # 与人工审批并发：人工那条赢了，这里什么都不做
            continue

        index, step = current_step(approval)
        db.add(
            ToolApprovalDecision(
                approval_id=approval.id,
                step=int(step.get("seq") or index + 1),
                actor=SWEEPER_ACTOR,
                decision=DECISION_EXPIRED,
                comment="超过审批时限，自动拒绝",
            )
        )

        run = db.get(Run, approval.run_id)
        if run is not None and run.status == STATUS_WAITING_APPROVAL:
            release_snapshot(run.code_mode_state)
            run.code_mode_state = None
            run.status = STATUS_FAILED
            run.error_code = "approval_expired"
            run.error_message = "审批超时，运行已终止"
            run.finished_at = now
            next_seq = (db.scalar(select(func.max(RunEvent.seq)).where(RunEvent.run_id == run.id)) or 0) + 1
            db.add(
                RunEvent(
                    run_id=run.id,
                    seq=next_seq,
                    type="run.failed",
                    payload={
                        "error_code": "approval_expired",
                        "approval_id": approval.id,
                        "tool": approval.tool_name,
                    },
                )
            )
        # 暂停发生在子运行上时，父运行也在等同一个审批：只终结子运行会留下一个
        # 永远等不到结果的父运行（没有人会再点一次这条已经过期的审批）。
        if run is not None and run.parent_run_id:
            parent = db.get(Run, run.parent_run_id)
            if parent is not None and parent.status == STATUS_WAITING_APPROVAL:
                release_snapshot(parent.code_mode_state)
                parent.code_mode_state = None
                parent.status = STATUS_FAILED
                parent.error_code = "subagent_approval_expired"
                parent.error_message = "子任务的审批超时，父运行已终止"
                parent.finished_at = now

        AuditService(db).record(
            action="tool.approval.expired",
            actor=SWEEPER_ACTOR,
            resource=f"tool:{approval.tool_name}",
            decision="deny",
            reason="超过审批时限，自动拒绝",
            detail={
                "run_id": approval.run_id,
                "approval_id": approval.id,
                "step": step.get("seq"),
                "total_steps": len(steps_of(approval)),
            },
        )
        expired += 1

    db.commit()
    if expired:
        logger.info(
            "expired pending approvals",
            extra={"fields": {"count": expired}},
        )
    return expired


async def approval_sweep_loop() -> None:
    """后台循环：定期回收超时审批。"""
    interval = max(1.0, settings.approval_sweep_tick_seconds)
    while True:
        try:
            await asyncio.sleep(interval)
            with SessionLocal() as db:
                expire_overdue(db)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("approval sweep tick failed")

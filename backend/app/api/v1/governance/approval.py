"""人工审批（HITL）：列表、详情，以及批准 / 拒绝两个决策端点。

多级审批时，批准只推进当前步骤；**最后一步**通过后才执行工具并从检查点
续跑同一个 run。任一步拒绝都会终止整条链，把"被拒绝"回灌给模型收尾。
超过 `APPROVAL_TTL_SECONDS` 未处理的审批由后台循环标记为 `expired`，
运行以 `approval_expired` 失败（见 `services/governance/approvals.py`）。

决策端点都可能返回 202（还有下一步 / 又有工具需要审批），因此响应模型是联合类型。
`ask_user_question` 的「回答」是第三种决策，单独放在 `approval_answer.py`——
它只回灌答案、不执行工具，和这里不是同一类动作。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_principal, principal_actor, require_permission
from app.api.helpers import get_or_404
from app.api.v1.governance.approval_shared import (
    APPROVAL_ERRORS,
    cancellable_approval_run,
    load_pending,
    pending_payload,
    resume_parent,
)
from app.core.security import READ, WRITE_AGENTS, Principal
from app.db.session import get_db
from app.models.entities import Conversation, Run, ToolApproval, ToolApprovalDecision
from app.schemas.dto import (
    ApprovalDecision,
    ApprovalDecisionRead,
    ApprovalPending,
    Page,
    SendMessageResponse,
    ToolApprovalRead,
    as_read,
)
from app.services.agents.collaboration.subagents import SPAWN_TOOL_NAME
from app.services.agents.runtime.agent_runtime import AgentRuntime
from app.services.audit.service import AuditService
from app.services.governance import abac
from app.services.governance.approvals import (
    APPROVAL_PENDING,
    ApprovalRequired,
    approve_step,
    reject_approval,
)
from app.services.tooling.core.gateway import ToolCallOutcome, ToolGateway

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200

router = APIRouter(prefix="/api/v1", tags=["approvals"], dependencies=[Depends(get_principal)])


@router.get("/approvals", response_model=Page[ToolApprovalRead], responses=APPROVAL_ERRORS)
def list_approvals(
    approval_status: str | None = Query(default=APPROVAL_PENDING, alias="status"),
    limit: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    offset: int = Query(0, ge=0),
    conversation_id: str | None = Query(None),
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    query = select(ToolApproval)
    counter = select(func.count()).select_from(ToolApproval)
    if conversation_id is not None:
        conversation = get_or_404(db, Conversation, conversation_id, "Conversation")
        abac.enforce(db, principal, action="read", resource_type="conversation", resource=conversation)
        runs = select(Run.id).where(Run.conversation_id == conversation_id)
        query = query.where(ToolApproval.run_id.in_(runs))
        counter = counter.where(ToolApproval.run_id.in_(runs))
    if approval_status:
        query = query.where(ToolApproval.status == approval_status)
        counter = counter.where(ToolApproval.status == approval_status)

    total = db.scalar(counter) or 0
    items = db.scalars(
        query.order_by(ToolApproval.created_at.desc(), ToolApproval.id).limit(limit).offset(offset)
    ).all()
    return Page[ToolApprovalRead](items=as_read(ToolApprovalRead, items), total=total, limit=limit, offset=offset)


@router.get("/approvals/{approval_id}", response_model=ToolApprovalRead, responses=APPROVAL_ERRORS)
def get_approval(
    approval_id: str,
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """审批详情：带每一步的结论，用来回答「卡在哪一级、谁批过」。"""
    approval = get_or_404(db, ToolApproval, approval_id, "Approval")
    decisions = db.scalars(
        select(ToolApprovalDecision)
        .where(ToolApprovalDecision.approval_id == approval.id)
        .order_by(ToolApprovalDecision.step, ToolApprovalDecision.created_at)
    ).all()
    item = ToolApprovalRead.model_validate(approval)
    return item.model_copy(update={"decisions": [ApprovalDecisionRead.model_validate(d) for d in decisions]})


@router.post(
    "/approvals/{approval_id}/approve",
    response_model=SendMessageResponse | ApprovalPending,
    responses={
        **APPROVAL_ERRORS,
        202: {"model": ApprovalPending, "description": "还有下一步或又有工具需要审批"},
    },
)
async def approve(
    approval_id: str,
    payload: ApprovalDecision,
    response: Response,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    approval, run = load_pending(db, approval_id)
    actor = principal_actor(principal)

    finished = approve_step(
        db,
        approval,
        principal=principal,
        actor=actor,
        comment=payload.reason,
    )
    if not finished:
        # 中间步骤：只推进指针，运行继续等下一级
        db.commit()
        response.status_code = status.HTTP_202_ACCEPTED
        return pending_payload(approval)

    # 最后一步：先落"整条审批通过"的结论，再执行工具
    AuditService(db).record(
        action="tool.approval.approved",
        actor=actor,
        resource=f"tool:{approval.tool_name}",
        decision="allow",
        reason="人工批准",
        detail={"run_id": approval.run_id, "approval_id": approval.id},
    )
    db.commit()

    try:
        with cancellable_approval_run(db, run, principal.key_id):
            outcome = await ToolGateway(db).invoke(
                run_id=run.id,
                tool_name=approval.tool_name,
                arguments=approval.arguments,
                agent_id=approval.agent_id,
                conversation_id=approval.conversation_id,
                approved=True,
                # 复用暂停时那条 invocation，避免重复调用记录。
                invocation_id=approval.invocation_id,
            )
            user_message, assistant_message = await AgentRuntime().resume(
                db,
                run,
                decision="approved",
                actor=actor,
                outcome=outcome,
                approved_call_id=approval.call_id,
            )
            # 子运行结束了：把它的最终回答回填给父运行那次 spawn 调用，再续跑父运行。
            parent_result = await resume_parent(
                db,
                run,
                ToolCallOutcome(
                    invocation_id="",
                    tool_name=SPAWN_TOOL_NAME,
                    status="succeeded",
                    allowed=True,
                    reason="子任务完成",
                    result={"answer": assistant_message.content, "child_run_id": run.id},
                ),
                actor=actor,
            )
            if parent_result is not None:
                user_message, assistant_message = parent_result
                run = db.get(Run, run.parent_run_id) or run
    except ApprovalRequired as exc:
        db.commit()
        response.status_code = status.HTTP_202_ACCEPTED
        return ApprovalPending(
            run_id=exc.run_id,
            approval_id=exc.approval_id,
            tool=exc.tool_name,
        )

    return SendMessageResponse.from_orm_messages(
        run_id=run.id,
        user_message=user_message,
        assistant_message=assistant_message,
    )


@router.post(
    "/approvals/{approval_id}/reject",
    response_model=SendMessageResponse | ApprovalPending,
    responses={
        **APPROVAL_ERRORS,
        202: {"model": ApprovalPending, "description": "又有工具需要审批"},
    },
)
async def reject(
    approval_id: str,
    payload: ApprovalDecision,
    response: Response,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    approval, run = load_pending(db, approval_id)
    actor = principal_actor(principal)

    reject_approval(
        db,
        approval,
        principal=principal,
        actor=actor,
        reason=payload.reason,
    )
    db.commit()

    try:
        with cancellable_approval_run(db, run, principal.key_id):
            user_message, assistant_message = await AgentRuntime().resume(
                db,
                run,
                decision="rejected",
                actor=actor,
                reason=payload.reason,
            )
            # 子任务被拒：父运行不能继续等下去，用失败结果续跑父运行。
            parent_result = await resume_parent(
                db,
                run,
                ToolCallOutcome(
                    invocation_id="",
                    tool_name=SPAWN_TOOL_NAME,
                    status="failed",
                    allowed=True,
                    reason="子任务审批被拒绝",
                    error_code="subagent_rejected",
                    error_message="子任务的审批被拒绝，子任务没有执行。请换一种做法或让用户重新选择。",
                ),
                actor=actor,
            )
            if parent_result is not None:
                user_message, assistant_message = parent_result
                run = db.get(Run, run.parent_run_id) or run
    except ApprovalRequired as exc:
        db.commit()
        response.status_code = status.HTTP_202_ACCEPTED
        return ApprovalPending(
            run_id=exc.run_id,
            approval_id=exc.approval_id,
            tool=exc.tool_name,
        )

    return SendMessageResponse.from_orm_messages(
        run_id=run.id,
        user_message=user_message,
        assistant_message=assistant_message,
    )

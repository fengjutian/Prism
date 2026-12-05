"""人工审批（HITL）：批准或拒绝待执行的工具调用。

多级审批时，批准只推进当前步骤；**最后一步**通过后才执行工具并从检查点
续跑同一个 run。任一步拒绝都会终止整条链，把"被拒绝"回灌给模型收尾。
超过 `APPROVAL_TTL_SECONDS` 未处理的审批由后台循环标记为 `expired`，
运行以 `approval_expired` 失败（见 `services/governance/approvals.py`）。

两个决策端点都可能返回 202（还有下一步 / 又有工具需要审批），
因此响应模型是联合类型。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_principal, principal_actor, require_permission
from app.api.helpers import get_or_404
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_AGENTS, Principal
from app.db.session import get_db
from app.models.entities import Run, ToolApproval, ToolApprovalDecision, ToolInvocation, now_utc
from app.schemas.dto import (
    ApprovalAnswer,
    ApprovalDecision,
    ApprovalDecisionRead,
    ApprovalPending,
    ErrorEnvelope,
    Page,
    SendMessageResponse,
    ToolApprovalRead,
)
from app.services.agents.agent_runtime import AgentRuntime
from app.services.audit.service import AuditService
from app.services.execution.runs import STATUS_WAITING_APPROVAL
from app.services.governance.approvals import (
    APPROVAL_PENDING,
    ApprovalRequired,
    approve_step,
    pending_info,
    reject_approval,
)
from app.services.tooling.ask_user import ASK_USER_TOOL
from app.services.tooling.tool_gateway import ToolCallOutcome, ToolGateway

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200

_ERRORS = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    404: {"model": ErrorEnvelope, "description": "资源不存在"},
    409: {"model": ErrorEnvelope, "description": "审批已处理或运行状态不匹配"},
}

router = APIRouter(prefix="/api/v1", tags=["approvals"], dependencies=[Depends(get_principal)])


@router.get("/approvals", response_model=Page[ToolApprovalRead], responses=_ERRORS)
def list_approvals(
    approval_status: str | None = Query(default=APPROVAL_PENDING, alias="status"),
    limit: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    offset: int = Query(0, ge=0),
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    query = select(ToolApproval)
    counter = select(func.count()).select_from(ToolApproval)
    if approval_status:
        query = query.where(ToolApproval.status == approval_status)
        counter = counter.where(ToolApproval.status == approval_status)

    total = db.scalar(counter) or 0
    items = db.scalars(
        query.order_by(ToolApproval.created_at.desc(), ToolApproval.id).limit(limit).offset(offset)
    ).all()
    return Page[ToolApprovalRead](items=items, total=total, limit=limit, offset=offset)


@router.get("/approvals/{approval_id}", response_model=ToolApprovalRead, responses=_ERRORS)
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


def _load_pending(db: Session, approval_id: str) -> tuple[ToolApproval, Run]:
    approval = get_or_404(db, ToolApproval, approval_id, "Approval")
    if approval.status != APPROVAL_PENDING:
        raise AppError(ErrorCode.CONFLICT, "该审批已被处理", status_code=409)

    run = db.get(Run, approval.run_id)
    if run is None or run.status != STATUS_WAITING_APPROVAL:
        raise AppError(ErrorCode.CONFLICT, "运行不在等待审批状态", status_code=409)
    return approval, run


def _pending_payload(approval: ToolApproval) -> ApprovalPending:
    info = pending_info(approval)
    return ApprovalPending(
        run_id=approval.run_id,
        approval_id=approval.id,
        tool=approval.tool_name,
        **info,
    )


@router.post(
    "/approvals/{approval_id}/approve",
    response_model=SendMessageResponse | ApprovalPending,
    responses={**_ERRORS, 202: {"model": ApprovalPending, "description": "还有下一步或又有工具需要审批"}},
)
async def approve(
    approval_id: str,
    payload: ApprovalDecision,
    response: Response,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    approval, run = _load_pending(db, approval_id)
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
        return _pending_payload(approval)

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

    outcome = await ToolGateway(db).invoke(
        run_id=run.id,
        tool_name=approval.tool_name,
        arguments=approval.arguments,
        agent_id=approval.agent_id,
        conversation_id=approval.conversation_id,
        approved=True,
        # 复用暂停时那条 invocation，别让一次逻辑调用在记录里出现两行
        invocation_id=approval.invocation_id,
    )

    try:
        user_message, assistant_message = await AgentRuntime().resume(
            db,
            run,
            decision="approved",
            actor=actor,
            outcome=outcome,
            approved_call_id=approval.call_id,
        )
    except ApprovalRequired as exc:
        db.commit()
        response.status_code = status.HTTP_202_ACCEPTED
        return ApprovalPending(
            run_id=exc.run_id,
            approval_id=exc.approval_id,
            tool=exc.tool_name,
        )

    return SendMessageResponse(
        run_id=run.id,
        user_message=user_message,
        assistant_message=assistant_message,
    )


@router.post(
    "/approvals/{approval_id}/reject",
    response_model=SendMessageResponse | ApprovalPending,
    responses={**_ERRORS, 202: {"model": ApprovalPending, "description": "又有工具需要审批"}},
)
async def reject(
    approval_id: str,
    payload: ApprovalDecision,
    response: Response,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    approval, run = _load_pending(db, approval_id)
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
        user_message, assistant_message = await AgentRuntime().resume(
            db,
            run,
            decision="rejected",
            actor=actor,
            reason=payload.reason,
        )
    except ApprovalRequired as exc:
        db.commit()
        response.status_code = status.HTTP_202_ACCEPTED
        return ApprovalPending(
            run_id=exc.run_id,
            approval_id=exc.approval_id,
            tool=exc.tool_name,
        )

    return SendMessageResponse(
        run_id=run.id,
        user_message=user_message,
        assistant_message=assistant_message,
    )


@router.post(
    "/approvals/{approval_id}/answer",
    response_model=SendMessageResponse | ApprovalPending,
    responses={
        **_ERRORS,
        202: {"model": ApprovalPending, "description": "续跑时又有工具需要审批"},
        422: {"model": ErrorEnvelope, "description": "该审批不是 ask_user_question"},
    },
)
async def answer_question(
    approval_id: str,
    payload: ApprovalAnswer,
    response: Response,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    """回答一次 `ask_user_question`，把答案当作工具结果续跑。

    与 `/approve` 的区别：**不执行工具本体**。审批在这里只是「模型等待输入」
    的载体，真正要回灌的是用户输入。
    """
    approval, run = _load_pending(db, approval_id)
    if approval.tool_name != ASK_USER_TOOL:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "该审批不是提问类调用，请用 /approve 或 /reject",
            status_code=422,
            details={"tool": approval.tool_name},
        )
    actor = principal_actor(principal)
    approve_step(db, approval, principal=principal, actor=actor, comment=payload.reason)

    result = {
        "answers": [
            {"question": item.question, "answer": item.answer} for item in payload.answers
        ],
        "hint": "这是用户的选择。按它继续，不要重复提问；如果与你的假设冲突，以用户回答为准。",
    }
    # 暂停时那条 invocation 还是 pending_approval：不更新的话，工具调用记录里
    # 永远停在一个假状态，事后排查会以为这次调用没有结果。
    invocation = db.get(ToolInvocation, approval.invocation_id) if approval.invocation_id else None
    if invocation is not None:
        invocation.status = "succeeded"
        invocation.result = result
        invocation.finished_at = now_utc()

    AuditService(db).record(
        action="tool.approval.answered",
        actor=actor,
        resource=f"tool:{approval.tool_name}",
        decision="allow",
        reason="用户回答了提问",
        detail={
            "run_id": approval.run_id,
            "approval_id": approval.id,
            "questions": len(payload.answers),
        },
    )
    db.commit()

    outcome = ToolCallOutcome(
        invocation_id=approval.invocation_id or "",
        tool_name=approval.tool_name,
        status="succeeded",
        allowed=True,
        reason="用户已回答",
        result=result,
    )
    try:
        user_message, assistant_message = await AgentRuntime().resume(
            db,
            run,
            decision="approved",
            actor=actor,
            outcome=outcome,
            approved_call_id=approval.call_id,
        )
    except ApprovalRequired as exc:
        db.commit()
        response.status_code = status.HTTP_202_ACCEPTED
        return ApprovalPending(
            run_id=exc.run_id,
            approval_id=exc.approval_id,
            tool=exc.tool_name,
        )

    return SendMessageResponse(
        run_id=run.id,
        user_message=user_message,
        assistant_message=assistant_message,
    )

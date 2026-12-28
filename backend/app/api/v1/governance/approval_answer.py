"""`ask_user_question` 的回答端点。

和 `/approve` / `/reject` 的区别：**不执行工具本体**。审批在这里只是
「模型等待输入」的载体，真正要回灌的是用户回答；因此它单独成模块，避免
审批主模块同时承担「执行工具」与「不执行工具」两种语义。
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_principal, principal_actor, require_permission
from app.api.v1.governance.approval_shared import (
    APPROVAL_ERRORS,
    cancellable_approval_run,
    load_pending,
    resume_parent,
)
from app.core.errors import AppError, ErrorCode
from app.core.request_context import request_id_var
from app.core.security import WRITE_AGENTS, Principal
from app.db.session import get_db
from app.models.entities import Run, RunEvent, ToolInvocation, now_utc
from app.schemas.dto import (
    ApprovalAnswer,
    ApprovalPending,
    ErrorEnvelope,
    SendMessageResponse,
)
from app.services.agents.collaboration.subagents import SPAWN_TOOL_NAME
from app.services.agents.runtime.agent_runtime import AgentRuntime
from app.services.audit.service import AuditService
from app.services.execution.runs import (
    STATUS_FAILED,
    STATUS_RUNNING,
    STATUS_WAITING_APPROVAL,
    RunRecorder,
    finalize_failure,
)
from app.services.governance.approvals import ApprovalRequired, approve_step
from app.services.tooling.builtin.ask_user import ASK_USER_TOOL
from app.services.tooling.core.gateway import ToolCallOutcome

router = APIRouter(prefix="/api/v1", tags=["approvals"], dependencies=[Depends(get_principal)])
logger = logging.getLogger(__name__)


@router.post(
    "/approvals/{approval_id}/answer",
    response_model=SendMessageResponse | ApprovalPending,
    responses={
        **APPROVAL_ERRORS,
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
    """回答一次 `ask_user_question`，把答案当作工具结果续跑。"""
    approval, run = load_pending(db, approval_id)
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
        "answers": [{"question": item.question, "answer": item.answer} for item in payload.answers],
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
        run_id=approval.run_id,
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
    failed_run_id = run.id
    failed_stage = "answer_resume"
    try:
        with cancellable_approval_run(db, run, principal.key_id):
            user_message, assistant_message = await AgentRuntime().resume(
                db,
                run,
                decision="approved",
                actor=actor,
                outcome=outcome,
                approved_call_id=approval.call_id,
            )
            # 提问发生在子运行里：子运行拿到答案跑完后，最终回答要回到父运行。
            if run.parent_run_id:
                failed_run_id = run.parent_run_id
                failed_stage = "parent_resume"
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
    except Exception as exc:
        if isinstance(exc, AppError) and exc.status_code < 500:
            raise
        request_id = request_id_var.get()
        logger.exception(
            "approval answer resume failed",
            extra={"fields": {"run_id": failed_run_id, "request_id": request_id, "stage": failed_stage}},
        )
        try:
            db.rollback()
            failed_run = db.get(Run, failed_run_id)
            if failed_run is not None and failed_run.status in {
                STATUS_RUNNING,
                STATUS_WAITING_APPROVAL,
                STATUS_FAILED,
            }:
                last_model_event = db.scalar(
                    select(RunEvent)
                    .where(RunEvent.run_id == failed_run_id, RunEvent.type == "model.request")
                    .order_by(RunEvent.seq.desc())
                    .limit(1)
                )
                diagnostics = {
                    "request_id": request_id,
                    "stage": failed_stage,
                    "exception_type": type(exc).__name__,
                    "iteration": (last_model_event.payload or {}).get("iteration")
                    if last_model_event is not None
                    else failed_run.checkpoint_iteration,
                }
                if failed_run.status == STATUS_FAILED:
                    RunRecorder(db, failed_run).event("run.resume_failed", **diagnostics)
                    db.commit()
                else:
                    finalize_failure(
                        db,
                        run_id=failed_run_id,
                        error_code=ErrorCode.INTERNAL_ERROR,
                        error_message="回答已保存，但任务续跑失败。请查看运行日志。",
                        fallback={},
                        diagnostics=diagnostics,
                    )
        except Exception:
            logger.exception(
                "failed to persist approval resume failure", extra={"fields": {"run_id": failed_run_id}}
            )
            db.rollback()
        raise AppError(
            ErrorCode.INTERNAL_ERROR,
            "回答已保存，但任务续跑失败。请查看运行日志。",
            status_code=500,
        ) from exc

    return SendMessageResponse.from_orm_messages(
        run_id=run.id,
        user_message=user_message,
        assistant_message=assistant_message,
    )

"""审批端点共用的状态机助手。

`/approve`、`/reject`、`/answer` 三个决策端点共享同一套前置校验与「子运行结束后
回填父运行」的逻辑。抽出来放在这里，而不是让两个路由模块互相 import 私有函数：

- `approval.py`（列表 / 详情 / 批准 / 拒绝）与 `approval_answer.py`（问答）都要用；
- 路由模块互相 import 会形成「谁先注册谁被导入」的隐式顺序，改成单向依赖更稳。
"""

from __future__ import annotations

import asyncio
from contextlib import contextmanager

from sqlalchemy.orm import Session

from app.api.contracts import ResponsesSpec
from app.api.helpers import get_or_404
from app.core.errors import AppError, ErrorCode
from app.models.entities import Run, ToolApproval, now_utc
from app.schemas.dto import ApprovalPending, ErrorEnvelope
from app.services.agents.collaboration.subagents import SPAWN_TOOL_NAME
from app.services.agents.recovery.run_checkpoint import checkpoint_user_message
from app.services.agents.runtime.agent_runtime import AgentRuntime
from app.services.execution.run_stream import get_run_hub
from app.services.execution.runs import STATUS_FAILED, STATUS_RUNNING, STATUS_WAITING_APPROVAL, finalize_failure
from app.services.governance.approvals import APPROVAL_PENDING, pending_info
from app.services.tooling.core.gateway import ToolCallOutcome

APPROVAL_ERRORS: ResponsesSpec = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    404: {"model": ErrorEnvelope, "description": "资源不存在"},
    409: {"model": ErrorEnvelope, "description": "审批已处理或运行状态不匹配"},
}


@contextmanager
def cancellable_approval_run(db: Session, run: Run, principal_key_id: str):
    """把审批续跑注册到聊天停止接口使用的运行通道。"""
    run_id = run.id
    parent_run_id = run.parent_run_id
    hub = get_run_hub()
    if hub.get(run_id) is not None:
        raise AppError(ErrorCode.CONFLICT, "任务仍在切换状态，请稍后重试", status_code=409)
    channel = hub.create(run_id)
    channel.conversation_id = run.conversation_id
    channel.principal_key_id = principal_key_id
    channel.task = asyncio.current_task()
    try:
        yield
    except asyncio.CancelledError:
        db.rollback()
        for candidate_id in (run_id, parent_run_id):
            if candidate_id is None:
                continue
            candidate = db.get(Run, candidate_id)
            if candidate is not None and candidate.status in {STATUS_RUNNING, STATUS_WAITING_APPROVAL}:
                finalize_failure(
                    db,
                    run_id=candidate_id,
                    error_code="run_cancelled",
                    error_message="任务已停止",
                    fallback={},
                )
        raise AppError("run_cancelled", "任务已停止", status_code=409) from None
    finally:
        channel.close()
        hub.discard(run_id)


def load_pending(db: Session, approval_id: str) -> tuple[ToolApproval, Run]:
    approval = get_or_404(db, ToolApproval, approval_id, "Approval")
    if approval.status != APPROVAL_PENDING:
        raise AppError(ErrorCode.CONFLICT, "该审批已被处理", status_code=409)

    run = db.get(Run, approval.run_id)
    if run is None or run.status != STATUS_WAITING_APPROVAL:
        raise AppError(ErrorCode.CONFLICT, "运行不在等待审批状态", status_code=409)
    checkpoint_user_message(db, run)
    return approval, run


def pending_payload(approval: ToolApproval) -> ApprovalPending:
    info = pending_info(approval)
    return ApprovalPending(
        run_id=approval.run_id,
        approval_id=approval.id,
        tool=approval.tool_name,
        **info,
    )


def _pending_spawn_call_id(run: Run) -> str | None:
    """父运行检查点里那次 `spawn_subagent` 调用的 call id。

    只认「同一批里恰好一个 spawn」：多个子代理同时暂停时，只回填一个结果会让另一个
    被重新派发一次（递归 + 重复计费），所以宁可判成无法续跑。
    """
    for message in reversed(run.checkpoint or []):
        if message.get("role") != "assistant":
            continue
        calls = message.get("tool_calls") or []
        spawn_ids = [
            str(call.get("id")) for call in calls if (call.get("function") or {}).get("name") == SPAWN_TOOL_NAME
        ]
        if spawn_ids:
            return spawn_ids[0] if len(spawn_ids) == 1 else None
    return None


def _fail_run(db: Session, run: Run, code: str, message: str) -> None:
    run.status = STATUS_FAILED
    run.error_code = code
    run.error_message = message
    run.finished_at = now_utc()
    db.flush()


async def resume_parent(db: Session, child: Run, outcome: ToolCallOutcome, *, actor: str):
    """子运行结束后，把结果回填成父运行那次 spawn 的返回值并续跑父运行。

    没有父运行（普通审批）时返回 None，调用方沿用子运行的返回值。
    """
    if not child.parent_run_id:
        return None
    parent = db.get(Run, child.parent_run_id)
    if parent is None or parent.status != STATUS_WAITING_APPROVAL:
        return None
    call_id = _pending_spawn_call_id(parent)
    if call_id is None:
        _fail_run(db, parent, "subagent_unresumable", "父运行里的子调用无法唯一定位，已终止")
        db.commit()
        return None
    return await AgentRuntime().resume(
        db,
        parent,
        decision="approved",
        actor=actor,
        outcome=outcome,
        approved_call_id=call_id,
    )

"""Run / RunEvent 记录。

此前 run_id 只活在日志里：能 grep，却不能按 id 回溯一次运行做过什么。
现在每次运行都有主体记录 + 追加式事件流。
"""

from __future__ import annotations

import logging
import socket
import time
from datetime import timedelta
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.request_context import principal_var, request_id_var
from app.models.entities import Message, Run, RunEvent, ToolInvocation, now_utc
from app.services.execution.code_mode_snapshot import release_snapshot
from app.services.usage_reporting.costing import record_run_cost

STATUS_RUNNING = "running"
STATUS_SUCCEEDED = "succeeded"
STATUS_FAILED = "failed"
STATUS_CANCELLED = "cancelled"
# 等待人工审批：检查点已落库，批准后从检查点续跑同一个 run
STATUS_WAITING_APPROVAL = "waiting_approval"
logger = logging.getLogger(__name__)


def explain_stop(
    db: Session, requested_id: str | None, current_id: str, agent_id: str | None, conversation_id: str | None
) -> dict[str, Any]:
    if not conversation_id or not agent_id:
        return {"found": False, "reason": "缺少会话上下文"}
    query = select(Run).where(Run.agent_id == agent_id, Run.conversation_id == conversation_id)
    query = query.where(Run.id == requested_id) if requested_id else query.where(Run.id != current_id)
    run = db.scalar(query.order_by(Run.started_at.desc(), Run.id.desc()).limit(1))
    if run is None:
        return {"found": False, "reason": "当前会话中未找到对应运行"}

    def last_call(success_only=False):
        query = select(ToolInvocation).where(ToolInvocation.run_id == run.id)
        if success_only:
            query = query.where(ToolInvocation.status == "succeeded")
        row = db.scalar(query.order_by(ToolInvocation.started_at.desc(), ToolInvocation.id.desc()).limit(1))
        return {"tool": row.tool_name, "status": row.status, "error_code": row.error_code} if row else None

    events = select(RunEvent).where(RunEvent.run_id == run.id).order_by(RunEvent.seq.desc())
    event = db.scalar(events.limit(1))
    stop_types = {
        "failed": "run.failed",
        "cancelled": "run.cancelled",
        "waiting_approval": "run.waiting_approval",
        "succeeded": "run.completed",
    }
    stop = (
        db.scalar(events.where(RunEvent.type == stop_types[run.status]).limit(1))
        if run.status in stop_types
        else None
    )
    details = (stop.payload or {}) if stop else {}
    code = run.error_code or details.get("error_code")
    reasons = {
        "running": "运行中",
        "succeeded": "已正常完成",
        "waiting_approval": "等待审批",
        "cancelled": "运行已取消",
    }
    return {
        "found": True,
        "run_id": run.id,
        "status": run.status,
        "error_code": code,
        "reason": str(
            run.error_message or details.get("error_message") or code or reasons.get(run.status, "停止原因未知")
        )[:1200],
        "stop_event": {"type": stop.type, "seq": stop.seq} if stop else None,
        "last_event": {"type": event.type, "seq": event.seq} if event else None,
        "last_tool": last_call(),
        "last_successful_tool": last_call(True),
    }


class RunRecorder:
    """按序写入事件，并在结束时结算 Run。"""

    def __init__(self, db: Session, run: Run) -> None:
        self._db = db
        self.run = run
        # 续跑时要接着已有的 seq 往下写，否则会与历史事件撞号
        self._seq = db.scalar(select(func.max(RunEvent.seq)).where(RunEvent.run_id == run.id)) or 0

    @property
    def db(self) -> Session:
        """本次运行的数据库会话。

        事件流以外的业务表（比如目标计划表）也要写进同一个事务，
        所以会话要能拿到——只给一个私有属性等于把这条路堵死。
        """
        return self._db

    def event(self, event_type: str, **payload: Any) -> None:
        self._seq += 1
        self._db.add(RunEvent(run_id=self.run.id, seq=self._seq, type=event_type, payload=payload))

    def succeed(
        self,
        *,
        iterations: int,
        tool_calls: int,
        answer_chars: int,
        prompt_chars: int,
        prompt_tokens: int | None = None,
        completion_tokens: int | None = None,
    ) -> None:
        self.run.status = STATUS_SUCCEEDED
        self.run.iterations = iterations
        self.run.tool_calls = tool_calls
        self.run.answer_chars = answer_chars
        self.run.prompt_chars = prompt_chars
        # None 表示模型没上报 token；写 0 会被当成"真的没消耗"
        self.run.prompt_tokens = prompt_tokens
        self.run.completion_tokens = completion_tokens
        self.run.finished_at = now_utc()
        # 计费快照与 token 在同一次事务里落库：分开写会出现「有 token 没金额」的窗口。
        record_run_cost(self._db, self.run)
        self.event(
            "run.completed",
            iterations=iterations,
            tool_calls=tool_calls,
            answer_chars=answer_chars,
            prompt_chars=prompt_chars,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
        )


# 模型侧的暂时性中断：保留安全断点，允许用户从最新模型边界继续同一次运行。
# 配置错误 / 非法请求等确定性失败不在此列，避免把不可恢复的故障也挂成可续跑。
RESUMABLE_MODEL_ERRORS = frozenset({"model_timeout", "model_unavailable", "model_provider_error", "rate_limited"})


def finalize_failure(
    db: Session,
    *,
    run_id: str,
    error_code: str,
    error_message: str,
    fallback: dict[str, Any],
    discard_message_id: str | None = None,
    diagnostics: dict[str, Any] | None = None,
) -> None:
    """记录失败。

    运行期间工具调用会自行提交（真实副作用不应被撤销），因此这里不能假设
    Run 行还没落库——存在就更新，不存在才插入。

    rollback 会丢掉最后一下模型调用刚写入、尚未提交的事件。先取出这些事件，
    待回滚后补写回去，否则「第几轮、卡在哪个阶段」在事故现场会完全消失。
    """
    pending_events = [
        (event.seq, event.type, event.payload or {})
        for event in list(db.new)
        if isinstance(event, RunEvent) and event.run_id == run_id
    ]
    db.rollback()

    run = db.get(Run, run_id)
    if run is None:
        run = Run(id=run_id, status=STATUS_FAILED, started_at=now_utc(), **fallback)
        db.add(run)

    cancelled = error_code == "run_cancelled"
    # 失败/取消后，等待审批时的 Code Mode 快照不再有恢复入口，直接清掉。
    release_snapshot(run.code_mode_state)
    run.code_mode_state = None
    run.status = STATUS_CANCELLED if cancelled else STATUS_FAILED
    if run.checkpoint and "_safe_model_boundary" in run.checkpoint[0] and error_code not in RESUMABLE_MODEL_ERRORS:
        run.checkpoint = None
        run.checkpoint_iteration = None
    run.error_code = error_code
    run.error_message = error_message
    run.finished_at = now_utc()
    principal = principal_var.get()
    controls = run.chat_controls or {}
    if (
        not cancelled
        and not run.parent_run_id
        and run.checkpoint is None
        and controls.get("rollback_files_on_failure") is True
        and "_file_compensation" not in controls
        and principal
        and run.key_id
        and principal.key_id == run.key_id
    ):
        run.chat_controls = {
            **controls,
            "_file_compensation": {
                "state": "pending",
                "attempt": 0,
                "due": int(time.time()) + 30,
                "host": socket.gethostname(),
                "method": principal.auth_method,
                "user_id": principal.user_id or "",
            },
        }
    if discard_message_id is not None and run.conversation_id is not None:
        db.execute(
            delete(Message).where(
                Message.id == discard_message_id,
                Message.conversation_id == run.conversation_id,
                Message.role == "user",
            )
        )

    existing_seq = set(db.scalars(select(RunEvent.seq).where(RunEvent.run_id == run_id)).all())
    preserved = 0
    for seq, event_type, payload in pending_events:
        if seq in existing_seq:
            continue
        db.add(RunEvent(run_id=run_id, seq=seq, type=event_type, payload=payload, tenant_id=run.tenant_id))
        existing_seq.add(seq)
        preserved += 1
    db.flush()

    next_seq = max(existing_seq, default=0) + 1
    summary = dict(diagnostics or {})
    last_event = db.scalar(
        select(RunEvent).where(RunEvent.run_id == run_id).order_by(RunEvent.seq.desc()).limit(1)
    )
    if last_event is not None:
        summary.setdefault("last_event", {"type": last_event.type, "seq": last_event.seq})
    last_model = db.scalar(
        select(RunEvent)
        .where(RunEvent.run_id == run_id, RunEvent.type == "model.request")
        .order_by(RunEvent.seq.desc())
        .limit(1)
    )
    if last_model is not None:
        iteration = (last_model.payload or {}).get("iteration")
        summary.setdefault("iteration", iteration)
        if isinstance(iteration, int) and iteration > (run.iterations or 0):
            run.iterations = iteration
    if preserved:
        summary.setdefault("preserved_events", preserved)
    db.add(
        RunEvent(
            run_id=run_id,
            seq=next_seq,
            type="run.cancelled" if cancelled else "run.failed",
            payload={
                **({"request_id": request_id_var.get()} if request_id_var.get() != "-" else {}),
                **summary,
                "error_code": error_code,
                "error_message": error_message,
            },
        )
    )
    db.commit()


def record_stream_failure(db: Session, run_id: str, exc: Exception) -> None:
    """Persist a transport-level failure when the runtime did not close the run."""
    try:
        db.rollback()
        run = db.get(Run, run_id)
        if run is None or run.status != STATUS_RUNNING:
            return
        last_event = db.scalar(
            select(RunEvent)
            .where(RunEvent.run_id == run_id, RunEvent.type == "model.request")
            .order_by(RunEvent.seq.desc())
            .limit(1)
        )
        finalize_failure(
            db,
            run_id=run_id,
            error_code="internal_error",
            error_message="服务器内部错误",
            fallback={},
            diagnostics={
                "stage": "chat_stream",
                "exception_type": type(exc).__name__,
                "iteration": (last_event.payload or {}).get("iteration") if last_event is not None else None,
            },
        )
    except Exception:
        logger.exception("failed to persist stream failure", extra={"fields": {"run_id": run_id}})
        db.rollback()


def runs_in_last_24h(db: Session, *, key_id: str | None) -> int:
    if key_id is None:
        return 0
    since = now_utc() - timedelta(days=1)
    return (
        db.scalar(select(func.count()).select_from(Run).where(Run.key_id == key_id, Run.started_at >= since)) or 0
    )

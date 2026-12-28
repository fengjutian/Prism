"""持久化工作流执行：把「运行一次 Agent」拆成可续跑的步骤。

## 为什么需要它

现在一次运行发生在 HTTP 请求里：进程重启、部署滚动、机器挂掉，
这次运行就停在半截，而且**没有办法知道停在哪一步**。
`runs` 表记录了运行结果，但没有「编排状态」——重跑只能靠人。

这里只加一层很薄的编排：

```text
prepare ──▶ respond ──▶ finish
 校验会话     调一次 AgentRuntime    写输出
```

每一步完成后提交 `workflow_executions.step`。续跑从这一步接着走，
而不是从头再来。

## 关键取舍：`respond` 必须幂等

`AgentRuntime.respond` 会写用户消息、调模型、写助手消息——重复执行就是重复花钱。
所以 `respond` 用一个**确定的 run_id**（创建执行时就生成），并在执行前检查：

- `Run` 不存在 → 正常执行；
- `Run` 已成功 → 从会话里取回那次回复，**不再调模型**；
- `Run` 存在但没成功（进程死在半截）→ 标记 `workflow_interrupted` 并失败，
  让操作者决定重试还是放弃。

第三条是刻意的：自动重跑半截运行会产生重复消息、重复 token 消耗，
甚至重复工具副作用。**宁可停下来，也不猜。**

## 后端

`advance()` 是唯一入口：谁调用它都行——进程内循环（默认）、
或者 Temporal 的 Activity（`temporal_worker.py`）。工作流代码不认识 Temporal。
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from functools import partial
from importlib import import_module
from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.request_context import run_id_var
from app.core.tenancy import set_tenant
from app.db.session import SessionLocal
from app.db.tenancy import INCLUDE_ALL_TENANTS
from app.models.base import now_utc
from app.models.entities import Conversation, Message, Run
from app.models.workflow import WorkflowExecution
from app.services.agents.runtime.agent_runtime import AgentRuntime

_load_graph = partial(import_module, "app.workflows.graph")

logger = logging.getLogger(__name__)

KIND_AGENT_RUN = "agent_run"
KIND_WORKFLOW_RUN = "workflow_run"

STATUS_PENDING = "pending"
STATUS_RUNNING = "running"
STATUS_SUCCEEDED = "succeeded"
STATUS_FAILED = "failed"
TERMINAL = (STATUS_SUCCEEDED, STATUS_FAILED)

STEPS = ("prepare", "respond", "finish")


def create_execution(
    db: Session, *, conversation_id: str, content: str, kind: str = KIND_AGENT_RUN
) -> WorkflowExecution:
    """创建执行记录。run_id 在这一刻就固定下来，供 `respond` 幂等使用。"""
    execution = WorkflowExecution(
        kind=kind,
        status=STATUS_PENDING,
        step=0,
        payload={
            "conversation_id": conversation_id,
            "content": content,
            "run_id": f"run_{uuid4().hex}",
        },
        attempts=0,
        created_at=now_utc(),
    )
    db.add(execution)
    db.flush()
    return execution


def _load(session: Session, execution_id: str) -> WorkflowExecution:
    """按 id 取执行记录。

    执行记录本身是租户作用域表，但「拿 id 来找租户」这件事必须在过滤之前——
    所以显式 `include_all_tenants`，随后立刻 `set_tenant` 把后续查询关进租户。
    """
    execution = session.scalar(
        select(WorkflowExecution)
        .where(WorkflowExecution.id == execution_id)
        .execution_options(**{INCLUDE_ALL_TENANTS: True})
    )
    if execution is None:
        raise LookupError(f"工作流执行不存在：{execution_id}")
    set_tenant(execution.tenant_id)
    return execution


def _fail(execution: WorkflowExecution, code: str, message: str) -> None:
    execution.status = STATUS_FAILED
    execution.error_code = code
    execution.error_message = message[:2000]
    execution.finished_at = now_utc()


def _step_prepare(db: Session, execution: WorkflowExecution) -> None:
    conversation_id = str(execution.payload.get("conversation_id") or "")
    conversation = db.get(Conversation, conversation_id) if conversation_id else None
    if conversation is None:
        _fail(execution, "conversation_not_found", "会话不存在或不属于当前租户")
        return
    if execution.started_at is None:
        execution.started_at = now_utc()
    execution.status = STATUS_RUNNING
    execution.step = 1


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _assistant_message_after(db: Session, conversation_id: str, since) -> Message | None:
    """取会话里 `since` 之后最近的一条助手消息。

    时间比较放在 Python 里：SQLite 读出来的是 naive 时间，直接和带时区的
    `since` 比会得到「永远不匹配」或类型错误。
    """
    since_utc = _as_utc(since)
    messages = db.scalars(
        select(Message)
        .where(Message.conversation_id == conversation_id, Message.role == "assistant")
        .order_by(Message.created_at.desc())
        .limit(5)
    ).all()
    for message in messages:
        created = _as_utc(message.created_at)
        if since_utc is None or (created is not None and created >= since_utc):
            return message
    return None


def _step_respond(db: Session, execution: WorkflowExecution) -> None:
    """调一次 Agent 运行。幂等：Run 已存在时不再重复执行。"""
    conversation_id = str(execution.payload.get("conversation_id") or "")
    content = str(execution.payload.get("content") or "")
    run_id = str(execution.payload.get("run_id") or f"run_{uuid4().hex}")

    conversation = db.get(Conversation, conversation_id)
    if conversation is None:
        _fail(execution, "conversation_not_found", "会话不存在或不属于当前租户")
        return

    existing = db.get(Run, run_id)
    if existing is not None:
        if existing.status != "succeeded" or existing.started_at is None:
            _fail(
                execution,
                "workflow_interrupted",
                f"上一次运行 {run_id} 没有正常结束（状态 {existing.status}）；"
                "为避免重复扣费与重复消息，请人工确认后重试",
            )
            return
        message = _assistant_message_after(db, conversation_id, existing.started_at)
        if message is None:
            _fail(execution, "workflow_interrupted", "运行已记录成功，但找不到对应的回复消息")
            return
        execution.payload = {**execution.payload, "answer": message.content}
        execution.step = 2
        return

    token = run_id_var.set(run_id)
    try:
        _, assistant = asyncio.run(AgentRuntime().respond(db, conversation, content))
    finally:
        run_id_var.reset(token)

    execution.payload = {**execution.payload, "answer": assistant.content, "run_id": run_id}
    execution.step = 2


def _step_finish(db: Session, execution: WorkflowExecution) -> None:
    execution.output = {
        "run_id": execution.payload.get("run_id"),
        "conversation_id": execution.payload.get("conversation_id"),
        "answer": execution.payload.get("answer"),
    }
    execution.status = STATUS_SUCCEEDED
    execution.step = len(STEPS)
    execution.finished_at = now_utc()


_STEP_FUNCTIONS = {
    "prepare": _step_prepare,
    "respond": _step_respond,
    "finish": _step_finish,
}


def advance(execution_id: str) -> dict[str, Any]:
    """执行**下一步**并提交，返回 `{status, step}`。

    这是工作流的唯一入口：进程内循环与 Temporal Activity 都调用它。
    """
    with SessionLocal() as session:
        execution = _load(session, execution_id)
        if execution.status in TERMINAL:
            return {"status": execution.status, "step": execution.step}
        if execution.kind == KIND_WORKFLOW_RUN:
            # 节点图有自己的提交节奏（一个节点一次提交），交给 graph 推进
            graph = _load_graph()

            session.rollback()
            return graph.advance(execution_id)

        execution.attempts = (execution.attempts or 0) + 1
        execution.started_at = execution.started_at or now_utc()
        execution.status = STATUS_RUNNING

        if execution.step >= len(STEPS):
            execution.status = STATUS_SUCCEEDED
            execution.finished_at = execution.finished_at or now_utc()
            session.commit()
            return {"status": execution.status, "step": execution.step}

        step_name = STEPS[execution.step]
        try:
            _STEP_FUNCTIONS[step_name](session, execution)
        except Exception as exc:
            logger.exception("workflow step failed", extra={"fields": {"step": step_name}})
            # 失败步骤可能留下未提交的半截状态：先回滚，再重新取一次记录写失败。
            session.rollback()
            execution = _load(session, execution_id)
            _fail(execution, "workflow_error", f"{step_name} 失败：{exc}")
        session.commit()
        return {"status": execution.status, "step": execution.step}


def run_to_completion(execution_id: str, *, max_steps: int = 8) -> dict[str, Any]:
    """进程内后端：一步步跑到底（每一步独立提交，中途崩溃可续跑）。"""
    with SessionLocal() as session:
        execution = _load(session, execution_id)
        if execution.kind == KIND_WORKFLOW_RUN:
            graph = _load_graph()

            return graph.run_to_completion(execution_id)

    result: dict[str, Any] = {"status": STATUS_PENDING, "step": 0}
    for _ in range(max_steps):
        result = advance(execution_id)
        if result["status"] in TERMINAL:
            break
    return result


def resume(execution_id: str) -> dict[str, Any]:
    """续跑：只接受「还没结束」的执行；已失败的执行不自动重试。"""
    with SessionLocal() as session:
        execution = _load(session, execution_id)
        if execution.status in TERMINAL:
            return {"status": execution.status, "step": execution.step}
    return run_to_completion(execution_id)


def mark_failed(execution_id: str, code: str, message: str) -> None:
    """把执行标记为失败。后台启动失败（连不上 Temporal 等）走这里。"""
    with SessionLocal() as session:
        execution = _load(session, execution_id)
        if execution.status in TERMINAL:
            return
        _fail(execution, code, message)
        session.commit()

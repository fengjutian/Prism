"""运行记录查询与当前身份。"""

from __future__ import annotations

import asyncio
import time

from fastapi import APIRouter, Depends, Header, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.api.contracts import ResponsesSpec
from app.api.deps import get_principal, require_permission
from app.api.helpers import count_rows, get_or_404
from app.api.sse import sse_event
from app.api.v1.execution import grounding_console
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, Principal
from app.db.session import SessionLocal, get_db
from app.models.entities import AuditLog, Conversation, Run, RunEvent, ToolInvocation
from app.schemas.dto import ErrorEnvelope, MeRead, Page, RunEventRead, RunRead, as_read
from app.services.audit.service import prefix_condition
from app.services.governance import abac

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200

_ERRORS: ResponsesSpec = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    404: {"model": ErrorEnvelope, "description": "资源不存在"},
}

router = APIRouter(prefix="/api/v1", tags=["runs"], dependencies=[Depends(get_principal)])
router.include_router(grounding_console.router)


def _read_run(db: Session, principal: Principal, run_id: str) -> Run:
    run = get_or_404(db, Run, run_id, "Run")
    if run.conversation_id is not None:
        conversation = db.get(Conversation, run.conversation_id)
        if conversation is not None:
            abac.enforce(db, principal, action="read", resource_type="conversation", resource=conversation)
        elif abac.conversation_read_filter(db, principal, Run.conversation_id):
            raise AppError(ErrorCode.NOT_FOUND, "Conversation not found", status_code=404)
    return run


@router.get("/runs/{run_id}/resources", responses=_ERRORS)
def run_resources(
    run_id: str, principal: Principal = Depends(require_permission(READ)), db: Session = Depends(get_db)
):
    from app.models.entities import RunCost

    run = _read_run(db, principal, run_id)
    cost = db.scalar(select(RunCost).where(RunCost.run_id == run.id))
    calls = count_rows(db, ToolInvocation, ToolInvocation.run_id == run.id)
    return {
        "calls": max(calls, run.tool_calls or 0),
        "tokens": run.prompt_tokens + run.completion_tokens
        if run.prompt_tokens is not None and run.completion_tokens is not None
        else None,
        "cost": cost.total_cost_micros if cost and cost.priced else None,
        "currency": cost.currency if cost and cost.priced else None,
        "limits": {k: (run.chat_controls or {}).get(k, 0) for k in ("turns", "seconds", "calls")},
    }


@router.get("/me", response_model=MeRead)
def whoami(principal: Principal = Depends(get_principal)):
    return MeRead(
        key_id=principal.key_id,
        name=principal.name,
        role=principal.role,
        permissions=sorted(principal.permissions),
        auth_method=principal.auth_method,
        platform_admin=principal.platform_admin,
        impersonator=principal.impersonator,
        impersonation_mode=principal.impersonation_mode,
        system_prompt_max_chars=settings.system_prompt_limit,
    )


@router.get("/runs", response_model=Page[RunRead])
def list_runs(
    agent_id: str | None = Query(default=None),
    conversation_id: str | None = Query(default=None),
    status: str | None = Query(default=None),
    q: str | None = Query(default=None, max_length=200),
    limit: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    offset: int = Query(0, ge=0),
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """运行列表：筛选 + 分页。

    `q` 是**前缀**匹配，同时命中运行 id 与会话 id——界面上只有一个搜索框，
    用户手里可能是 `run_2714…` 也可能是 `conv_…`。通配符由
    `prefix_condition` 转义，搜 `%` 不会变成「匹配全部」。
    """
    conversation_filter = abac.conversation_read_filter(db, _principal, Run.conversation_id)
    conditions = [or_(Run.conversation_id.is_(None), *conversation_filter)] if conversation_filter else []
    if agent_id:
        conditions.append(Run.agent_id == agent_id)
    if conversation_id:
        conditions.append(Run.conversation_id == conversation_id)
    if status:
        conditions.append(Run.status == status)
    if q and q.strip():
        term = q.strip()
        conditions.append(or_(prefix_condition(Run.id, term), prefix_condition(Run.conversation_id, term)))

    total = count_rows(db, Run, *conditions)
    statement = select(Run)
    if conditions:
        statement = statement.where(*conditions)
    items = db.scalars(statement.order_by(Run.started_at.desc(), Run.id).limit(limit).offset(offset)).all()
    return Page[RunRead](items=as_read(RunRead, items), total=total, limit=limit, offset=offset)


@router.get("/run-logs", response_model=Page[RunEventRead])
def list_run_logs(
    run_id: str | None = Query(default=None, max_length=200),
    request_id: str | None = Query(default=None, max_length=60),
    event_type: str | None = Query(default=None, max_length=100),
    limit: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    offset: int = Query(0, ge=0),
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    visible_runs = select(Run.id)
    conversation_filter = abac.conversation_read_filter(db, principal, Run.conversation_id)
    if conversation_filter:
        visible_runs = visible_runs.where(or_(Run.conversation_id.is_(None), *conversation_filter))
    if run_id and run_id.strip():
        visible_runs = visible_runs.where(prefix_condition(Run.id, run_id.strip()))
    if request_id and request_id.strip():
        linked_run_id = func.coalesce(AuditLog.run_id, AuditLog.detail["run_id"].as_string())
        linked_runs = select(linked_run_id).where(
            AuditLog.tenant_id == principal.tenant_id,
            AuditLog.request_id == request_id.strip(),
        )
        visible_runs = visible_runs.where(
            or_(
                Run.id.in_(linked_runs),
                Run.id.in_(
                    select(RunEvent.run_id).where(
                        RunEvent.tenant_id == principal.tenant_id,
                        RunEvent.type.in_(("run.failed", "run.resume_failed")),
                        RunEvent.payload["request_id"].as_string() == request_id.strip(),
                    )
                ),
            )
        )
    conditions = [RunEvent.run_id.in_(visible_runs)]
    if event_type and event_type.strip():
        conditions.append(prefix_condition(RunEvent.type, event_type.strip()))
    total = count_rows(db, RunEvent, *conditions)
    items = db.scalars(
        select(RunEvent)
        .where(*conditions)
        .order_by(RunEvent.created_at.desc(), RunEvent.run_id, RunEvent.seq.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return Page[RunEventRead](items=as_read(RunEventRead, items), total=total, limit=limit, offset=offset)


@router.get("/runs/{run_id}/timeline")
def read_timeline(
    run_id: str, principal: Principal = Depends(require_permission(READ)), db: Session = Depends(get_db)
):
    from app.services.execution.run_analysis import timeline

    summary, steps, repeats, _ = timeline(db, _read_run(db, principal, run_id))
    return {**summary, "steps": steps, "repeat_groups": repeats}


@router.get("/runs/{run_id}/preview-checks")
def read_preview_checks(
    run_id: str, principal: Principal = Depends(require_permission(READ)), db: Session = Depends(get_db)
):
    _read_run(db, principal, run_id)
    names = (
        "workspace.compare_layout",
        "workspace.trace_style",
        "workspace.smoke_test",
        "workspace.compare_interaction",
    )
    rows = db.execute(
        select(ToolInvocation.tool_name, ToolInvocation.arguments, ToolInvocation.result, ToolInvocation.status)
        .where(ToolInvocation.run_id == run_id, ToolInvocation.tool_name.in_(names))
        .order_by(ToolInvocation.started_at.desc())
        .limit(100)
    )
    items = []
    for name, args, result, status in rows:
        result = result or {}
        items.append(
            {
                "tool": name,
                "selector": (args or {}).get("selector"),
                "status": status,
                **{
                    key: result[key]
                    for key in ("matched", "ok", "delta_px", "style_changes", "winning_declaration", "viewport")
                    if key in result
                },
            }
        )
    return {"items": items}


@router.get("/runs/{run_id}/delivery-facts")
def read_delivery_facts(
    run_id: str, principal: Principal = Depends(require_permission(READ)), db: Session = Depends(get_db)
):
    """由事件推导的交付事实：视觉核对是否真的发生、本次运行有哪些产物。"""
    from app.services.execution.delivery_facts import delivery_facts

    _read_run(db, principal, run_id)
    return delivery_facts(db, run_id)


@router.get("/runs/{run_id}", response_model=RunRead, responses=_ERRORS)
def get_run(
    run_id: str,
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    return _read_run(db, _principal, run_id)


@router.get(
    "/runs/{run_id}/events/stream",
    responses={
        200: {
            "description": "SSE 事件回放：按 seq 续传，运行未结束时持续跟随",
            "content": {"text/event-stream": {}},
        },
        **_ERRORS,
    },
)
async def stream_run_events(
    run_id: str,
    after: int | None = Query(default=None, ge=0),
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """断线续传：回放某次运行已落库的事件。

    游标来自 `after` 查询参数或标准的 `Last-Event-ID` 头（两者取其一，`after` 优先）。
    运行仍在进行时会持续跟随，直到进入终态或超过 `RUN_STREAM_MAX_SECONDS`。

    注意：**增量文本不落库**，重连能拿到生命周期事件与最终消息，
    但拿不回断流前已经流出的那段文字。
    """
    _read_run(db, _principal, run_id)

    cursor = after
    if cursor is None:
        cursor = int(last_event_id) if last_event_id and last_event_id.isdigit() else 0

    poll = settings.run_stream_poll_seconds
    deadline = time.monotonic() + settings.run_stream_max_seconds

    async def event_stream():
        # 回放期间运行任务在写，独立会话 + WAL 保证两者不互相阻塞
        session = SessionLocal()
        emitted = cursor
        try:
            while True:
                rows = session.scalars(
                    select(RunEvent)
                    .where(RunEvent.run_id == run_id, RunEvent.seq > emitted)
                    .order_by(RunEvent.seq)
                ).all()
                for row in rows:
                    emitted = row.seq
                    yield sse_event({**row.payload, "type": row.type}, event_id=row.seq)

                # 结束只读事务，避免长时间持有快照
                session.commit()

                run = session.get(Run, run_id)
                status = run.status if run is not None else "missing"
                if status != "running":
                    yield sse_event({"type": "stream.end", "run_id": run_id, "status": status})
                    return
                if time.monotonic() > deadline:
                    yield sse_event(
                        {
                            "type": "stream.end",
                            "run_id": run_id,
                            "status": status,
                            "reason": "timeout",
                        }
                    )
                    return
                await asyncio.sleep(poll)
        finally:
            session.close()

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/runs/{run_id}/events", response_model=Page[RunEventRead], responses=_ERRORS)
def list_run_events(
    run_id: str,
    limit: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    offset: int = Query(0, ge=0),
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    _read_run(db, _principal, run_id)
    total = count_rows(db, RunEvent, RunEvent.run_id == run_id)
    items = db.scalars(
        select(RunEvent).where(RunEvent.run_id == run_id).order_by(RunEvent.seq).limit(limit).offset(offset)
    ).all()
    return Page[RunEventRead](items=as_read(RunEventRead, items), total=total, limit=limit, offset=offset)

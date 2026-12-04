"""运行记录查询与当前身份。"""

from __future__ import annotations

import asyncio
import time
from difflib import unified_diff

from fastapi import APIRouter, Depends, Header, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.api.deps import get_principal, require_permission
from app.api.helpers import count_rows, get_or_404
from app.api.sse import sse_event
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_AGENTS, Principal
from app.db.session import SessionLocal, get_db
from app.models.entities import Agent, Run, RunEvent, ToolInvocation
from app.schemas.dto import ErrorEnvelope, MeRead, Page, RunEventRead, RunRead
from app.services.audit.service import AuditService, prefix_condition
from app.services.governance import abac
from app.services.tooling.local_directory import LOCAL_DIRECTORY_WRITE_TOOLS, modify_local_file, read_local_file

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200

_ERRORS = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    404: {"model": ErrorEnvelope, "description": "资源不存在"},
}

router = APIRouter(prefix="/api/v1", tags=["runs"], dependencies=[Depends(get_principal)])


def _run_file_checkpoints(db: Session, principal: Principal, run_id: str):
    run = get_or_404(db, Run, run_id, "Run")
    agent = get_or_404(db, Agent, run.agent_id, "Agent")
    abac.enforce(db, principal, action="write", resource_type="agent", resource=agent)
    invocations = list(db.scalars(
        select(ToolInvocation).where(
            ToolInvocation.run_id == run_id,
            ToolInvocation.tool_name.in_(LOCAL_DIRECTORY_WRITE_TOOLS),
        )
        .order_by(ToolInvocation.started_at, ToolInvocation.id)
    ))
    return agent, invocations, run.finished_at is not None and run.checkpoint is None


@router.get("/runs/{run_id}/file-checkpoints")
def preview_file_checkpoints(
    run_id: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    agent, invocations, finished = _run_file_checkpoints(db, principal, run_id)
    files = []
    for invocation in invocations:
        checkpoint = invocation.file_checkpoint
        if not checkpoint:
            continue
        path = checkpoint["path"]
        if agent.local_directory_access != "edit" or agent.local_directory_grant_key != checkpoint["grant_key"]:
            raise AppError(ErrorCode.POLICY_DENIED, "Directory authorization has changed", status_code=403)
        current = read_local_file({"path": path}, grant_key=checkpoint["grant_key"])["text"]
        diff = "".join(unified_diff(
            checkpoint["before"].splitlines(keepends=True),
            checkpoint["after"].splitlines(keepends=True),
            fromfile=f"a/{path}", tofile=f"b/{path}",
        ))
        files.append({
            "path": path, "diff": diff, "conflict": current != checkpoint["after"],
            "rewound": bool(checkpoint.get("rewound")),
        })
    return {"files": files, "can_rewind": (
        finished and len(invocations) == len(files) == 1
        and not files[0]["conflict"] and not files[0]["rewound"]
    )}


@router.post("/runs/{run_id}/file-checkpoints/rewind")
def rewind_file_checkpoint(
    run_id: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    agent, invocations, finished = _run_file_checkpoints(db, principal, run_id)
    if not finished or len(invocations) != 1 or not invocations[0].file_checkpoint:
        raise AppError(
            ErrorCode.VALIDATION_ERROR, "Rewind requires one checkpoint in a finished run", status_code=409,
        )
    invocation = invocations[0]
    checkpoint = invocation.file_checkpoint
    if checkpoint.get("rewound"):
        raise AppError(ErrorCode.VALIDATION_ERROR, "Checkpoint already rewound", status_code=409)
    if agent.local_directory_access != "edit" or agent.local_directory_grant_key != checkpoint["grant_key"]:
        raise AppError(ErrorCode.POLICY_DENIED, "Directory authorization has changed", status_code=403)
    result = modify_local_file(
        {"path": checkpoint["path"], "text": checkpoint["before"]},
        grant_key=checkpoint["grant_key"], expected_text=checkpoint["after"],
    )
    invocation.file_checkpoint = {**checkpoint, "rewound": True}
    AuditService(db).record(
        action="run.file_checkpoint.rewind", actor=f"key:{principal.key_id}",
        resource=f"run:{run_id}", decision="allow", reason="Restored pre-write file content",
        detail={"invocation_id": invocation.id},
    )
    db.commit()
    return result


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
    conditions = []
    if agent_id:
        conditions.append(Run.agent_id == agent_id)
    if conversation_id:
        conditions.append(Run.conversation_id == conversation_id)
    if status:
        conditions.append(Run.status == status)
    if q and q.strip():
        term = q.strip()
        conditions.append(
            or_(prefix_condition(Run.id, term), prefix_condition(Run.conversation_id, term))
        )

    total = count_rows(db, Run, *conditions)
    statement = select(Run)
    if conditions:
        statement = statement.where(*conditions)
    items = db.scalars(
        statement.order_by(Run.started_at.desc(), Run.id).limit(limit).offset(offset)
    ).all()
    return Page[RunRead](items=items, total=total, limit=limit, offset=offset)


@router.get("/runs/{run_id}", response_model=RunRead, responses=_ERRORS)
def get_run(
    run_id: str,
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    return get_or_404(db, Run, run_id, "Run")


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
    get_or_404(db, Run, run_id, "Run")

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
    get_or_404(db, Run, run_id, "Run")
    total = count_rows(db, RunEvent, RunEvent.run_id == run_id)
    items = db.scalars(
        select(RunEvent)
        .where(RunEvent.run_id == run_id)
        .order_by(RunEvent.seq)
        .limit(limit)
        .offset(offset)
    ).all()
    return Page[RunEventRead](items=items, total=total, limit=limit, offset=offset)

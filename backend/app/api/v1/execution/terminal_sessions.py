"""受控命令控制台接口（会话模式）。

会话模式（`/terminal/sessions/*`）：命令之间共享同一个会话工作区，
但仍然是白名单命令、仍然逐条审计、仍然有生命周期上限。
默认关闭（`TERMINAL_SESSIONS_ENABLED`），没开时这些端点返回 404。
"""

from __future__ import annotations

from collections.abc import Callable

from fastapi import APIRouter, Depends, Response
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_principal, principal_actor, require_permission
from app.api.v1.execution.terminal import _ERRORS, _stream_execution
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_AGENTS, Principal
from app.db.session import SessionLocal
from app.schemas.terminal_dto import (
    TerminalSessionCommand,
    TerminalSessionDetail,
    TerminalSessionExecRequest,
    TerminalSessionExecResult,
    TerminalSessionFile,
    TerminalSessionFiles,
    TerminalSessionList,
    TerminalSessionRead,
)
from app.services.audit.service import AuditService
from app.services.execution import terminal, terminal_sessions
from app.services.execution.executor_client import ExecutorLogLine

router = APIRouter(prefix="/api/v1", tags=["terminal"], dependencies=[Depends(get_principal)])


def _session_read(session) -> TerminalSessionRead:
    return TerminalSessionRead(
        id=session.id,
        created_at=session.created_at,
        last_active_at=session.last_active_at,
        expires_at=session.created_at + max(1, settings.terminal_session_ttl_seconds),
        idle_expires_at=session.last_active_at + max(1, settings.terminal_session_idle_seconds),
        cwd=session.cwd,
        commands=session.commands,
        workspace_bytes=terminal_sessions.workspace_bytes(session.workspace_dir),
        status="active",
    )


def _require_session(principal: Principal, session_id: str):
    """按 (租户, 会话 id) 取会话。

    租户 id 是注册表键的一部分，所以**跨租户拿不到别人的会话**——
    不用在这里再写一遍租户比较。
    """
    session = terminal_sessions.get_registry().get(principal.tenant_id, session_id)
    if session is None:
        raise AppError(ErrorCode.NOT_FOUND, "会话不存在或已过期", status_code=404)
    return session


async def _execute_in_session(
    session,
    payload: TerminalSessionExecRequest,
    principal: Principal,
    db: Session,
    *,
    on_log: Callable[[ExecutorLogLine], None] | None = None,
) -> TerminalSessionExecResult:
    backend = terminal.active_backend()

    # **先审计后执行**：命令先过校验，合法就把「允许执行」落库，
    # 审计写完之后才进容器——容器跑失败时留痕也已经在了。
    state = {"allowed": False}

    def _audit_allow() -> None:
        state["allowed"] = True
        AuditService(db).record(
            action="terminal.session.exec",
            actor=principal_actor(principal),
            resource=f"terminal-session:{session.id}",
            decision="allow",
            reason="在终端会话里执行白名单命令",
            detail={
                "command": payload.command[:200],
                "session_id": session.id,
                "cwd": session.cwd,
                "backend": backend,
            },
        )
        db.commit()

    try:
        result = await terminal_sessions.execute_in_session(
            session,
            payload.command,
            timeout_seconds=payload.timeout_seconds,
            before_execute=_audit_allow,
            on_log=on_log,
        )
    except AppError as exc:
        # 命令被拒（校验没过）→ deny。执行器层面的失败已经有 allow 留痕，
        # 不再补一条 deny——那条记录说的是「策略拒绝」，不是「跑挂了」。
        if not state["allowed"]:
            AuditService(db).record(
                action="terminal.session.exec",
                actor=principal_actor(principal),
                resource=f"terminal-session:{session.id}",
                decision="deny",
                reason=exc.message[:200],
                detail={
                    "command": payload.command[:200],
                    "session_id": session.id,
                    "backend": backend,
                },
            )
            db.commit()
        raise

    return TerminalSessionExecResult(
        session_id=session.id,
        command=result.command,
        cwd=result.cwd,
        status=result.status,
        exit_code=result.exit_code,
        stdout=result.stdout,
        stderr=result.stderr,
        stdout_truncated=result.stdout_truncated,
        stderr_truncated=result.stderr_truncated,
        duration_ms=result.duration_ms,
        image="host" if backend == "host" else settings.executor_image,
        backend=backend,
    )


@router.post(
    "/terminal/sessions",
    response_model=TerminalSessionRead,
    status_code=201,
    responses=_ERRORS,
)
def create_session(
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    terminal_sessions.require_enabled()
    session = terminal_sessions.get_registry().create(principal.tenant_id)
    AuditService(db).record(
        action="terminal.session.create",
        actor=principal_actor(principal),
        resource=f"terminal-session:{session.id}",
        decision="allow",
        reason="创建终端会话",
        detail={"session_id": session.id},
    )
    db.commit()
    return _session_read(session)


@router.get("/terminal/sessions", response_model=TerminalSessionList, responses=_ERRORS)
def list_sessions(principal: Principal = Depends(require_permission(READ))):
    terminal_sessions.require_enabled()
    registry = terminal_sessions.get_registry()
    return TerminalSessionList(sessions=[_session_read(item) for item in registry.list(principal.tenant_id)])


@router.get(
    "/terminal/sessions/{session_id}",
    response_model=TerminalSessionDetail,
    responses=_ERRORS,
)
def get_session(
    session_id: str,
    principal: Principal = Depends(require_permission(READ)),
):
    terminal_sessions.require_enabled()
    session = _require_session(principal, session_id)
    read = _session_read(session)
    return TerminalSessionDetail(
        **read.model_dump(),
        history=[
            TerminalSessionCommand(
                command=item.get("command", ""),
                cwd=item.get("cwd", ""),
                status=item.get("status", ""),
                exit_code=item.get("exit_code"),
                stdout=item.get("stdout", ""),
                stderr=item.get("stderr", ""),
                duration_ms=item.get("duration_ms", 0),
                at=item.get("at", 0.0),
            )
            for item in session.history
        ],
    )


@router.post(
    "/terminal/sessions/{session_id}/exec",
    response_model=TerminalSessionExecResult,
    responses=_ERRORS,
)
async def exec_session_command(
    session_id: str,
    payload: TerminalSessionExecRequest,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    terminal_sessions.require_enabled()
    session = _require_session(principal, session_id)
    return await _execute_in_session(session, payload, principal, db)


@router.post(
    "/terminal/sessions/{session_id}/exec/stream",
    responses={200: {"content": {"text/event-stream": {}}}, **_ERRORS},
)
async def stream_exec_session_command(
    session_id: str,
    payload: TerminalSessionExecRequest,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
):
    terminal_sessions.require_enabled()
    session = _require_session(principal, session_id)

    async def worker(on_log: Callable[[ExecutorLogLine], None]) -> TerminalSessionExecResult:
        db = SessionLocal()
        try:
            return await _execute_in_session(session, payload, principal, db, on_log=on_log)
        finally:
            db.close()

    return StreamingResponse(_stream_execution(worker), media_type="text/event-stream")


@router.get(
    "/terminal/sessions/{session_id}/files",
    response_model=TerminalSessionFiles,
    responses=_ERRORS,
)
def list_session_files(
    session_id: str,
    principal: Principal = Depends(require_permission(READ)),
):
    terminal_sessions.require_enabled()
    session = _require_session(principal, session_id)
    return TerminalSessionFiles(
        session_id=session.id,
        files=[
            TerminalSessionFile(path=item["path"], size=item["size"], is_dir=item["is_dir"])
            for item in terminal_sessions.list_files(session)
        ],
    )


@router.delete(
    "/terminal/sessions/{session_id}",
    status_code=204,
    responses=_ERRORS,
)
def close_session(
    session_id: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    terminal_sessions.require_enabled()
    closed = terminal_sessions.get_registry().close(principal.tenant_id, session_id)
    AuditService(db).record(
        action="terminal.session.close",
        actor=principal_actor(principal),
        resource=f"terminal-session:{session_id}",
        decision="allow" if closed else "deny",
        reason="关闭终端会话" if closed else "会话不存在或已过期",
        detail={"session_id": session_id},
    )
    db.commit()
    if not closed:
        raise AppError(ErrorCode.NOT_FOUND, "会话不存在或已过期", status_code=404)
    return Response(status_code=204)

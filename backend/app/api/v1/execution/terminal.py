"""受控命令控制台接口（含会话模式）。

不是任意 shell：命令先过白名单与字符校验，再逐 token 引用后交给隔离执行器。

- 单次执行（`POST /terminal/exec`）：每次一个独立容器，**命令之间不保留状态**。
- 会话模式（`/terminal/sessions/*`）：命令之间共享同一个会话工作区，
  但仍然是白名单命令、仍然逐条审计、仍然有生命周期上限。
  默认关闭（`TERMINAL_SESSIONS_ENABLED`），没开时这些端点返回 404。
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

from fastapi import APIRouter, Depends, Response
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.api.contracts import ResponsesSpec
from app.api.deps import get_db, get_principal, principal_actor, require_permission
from app.api.sse import sse_event
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_AGENTS, Principal
from app.db.session import SessionLocal
from app.schemas.dto import ErrorEnvelope
from app.schemas.terminal_dto import (
    TerminalCatalog,
    TerminalCommandRead,
    TerminalExecRequest,
    TerminalExecResult,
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

logger = logging.getLogger(__name__)

_ERRORS: ResponsesSpec = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    404: {"model": ErrorEnvelope, "description": "会话不存在 / 功能未启用"},
    409: {"model": ErrorEnvelope, "description": "会话数或命令数达上限"},
    422: {"model": ErrorEnvelope, "description": "命令不在白名单 / 含控制字符"},
    501: {"model": ErrorEnvelope, "description": "隔离执行器未启用"},
    504: {"model": ErrorEnvelope, "description": "执行超时"},
}

router = APIRouter(prefix="/api/v1", tags=["terminal"], dependencies=[Depends(get_principal)])

_DESCRIPTIONS = {
    "pwd": "当前目录",
    "ls": "列出文件",
    "cat": "查看文本文件",
    "head": "看文件开头",
    "tail": "看文件结尾",
    "wc": "统计行/词/字节",
    "grep": "按模式搜索文本",
    "find": "按路径/名称查找",
    "du": "目录占用",
    "df": "磁盘占用",
    "file": "识别文件类型",
    "stat": "文件元信息",
    "sort": "排序",
    "uniq": "去重",
    "cut": "按列截取",
    "tr": "字符替换",
    "echo": "输出文本",
    "env": "查看环境变量",
    "uname": "系统信息",
    "whoami": "当前用户",
    "id": "用户与组",
    "date": "时间",
}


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


async def _execute_once(
    payload: TerminalExecRequest,
    principal: Principal,
    db: Session,
    *,
    on_log: Callable[[ExecutorLogLine], None] | None = None,
) -> TerminalExecResult:
    backend = terminal.active_backend()
    state = {"allowed": False}

    def _audit_allow(name: str) -> None:
        state["allowed"] = True
        AuditService(db).record(
            action="terminal.exec",
            actor=principal_actor(principal),
            resource="terminal",
            decision="allow",
            reason=f"执行白名单命令 {name}",
            detail={"command": payload.command[:200], "backend": backend},
        )
        db.commit()

    try:
        name, run = await terminal.execute(
            payload.command,
            timeout_seconds=payload.timeout_seconds,
            on_log=on_log,
            before_execute=_audit_allow,
        )
    except AppError as exc:
        if not state["allowed"]:
            AuditService(db).record(
                action="terminal.exec",
                actor=principal_actor(principal),
                resource="terminal",
                decision="deny",
                reason=exc.message[:200],
                detail={"command": payload.command[:200], "backend": backend},
            )
            db.commit()
        raise

    return TerminalExecResult(
        command=name,
        status=run.status,
        exit_code=run.exit_code,
        stdout=run.stdout,
        stderr=run.stderr,
        stdout_truncated=run.stdout_truncated,
        stderr_truncated=run.stderr_truncated,
        duration_ms=run.duration_ms,
        # 宿主直跑没有镜像；返回 host 而不是一个没跑过的镜像名。
        image="host" if backend == "host" else settings.executor_image,
        backend=backend,
    )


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


async def _stream_execution(
    worker: Callable[[Callable[[ExecutorLogLine], None]], Awaitable[Any]],
) -> AsyncIterator[str]:
    queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()

    def on_log(line: ExecutorLogLine) -> None:
        queue.put_nowait(("log", line))

    async def run() -> None:
        try:
            result = await worker(on_log)
        except AppError as exc:
            await queue.put(("error", (exc.code, exc.message, exc.status_code)))
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("terminal stream execution failed")
            await queue.put(("error", (ErrorCode.INTERNAL_ERROR, "执行失败", 500)))
        else:
            await queue.put(("completed", result))

    task = asyncio.create_task(run())
    try:
        while True:
            kind, data = await queue.get()
            if kind == "log":
                line: ExecutorLogLine = data
                yield sse_event({"type": "log", "stream": line.stream, "text": line.text})
            elif kind == "completed":
                yield sse_event({"type": "completed", "result": data.model_dump()})
                break
            else:
                code, message, status = data
                yield sse_event(
                    {"type": "error", "code": code, "message": message, "status": status}
                )
                break
    finally:
        if not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task


@router.get("/terminal/commands", response_model=TerminalCatalog, responses=_ERRORS)
def list_commands(_principal: Principal = Depends(require_permission(READ))):
    return TerminalCatalog(
        commands=[
            TerminalCommandRead(name=name, description=_DESCRIPTIONS.get(name, ""))
            for name in terminal.ALLOWED_COMMANDS
        ],
        allowed_commands=list(terminal.ALLOWED_COMMANDS),
        max_timeout_seconds=terminal.MAX_TIMEOUT_SECONDS,
        max_command_chars=terminal.MAX_COMMAND_CHARS,
        sessions_enabled=settings.terminal_sessions_enabled,
        backend=terminal.active_backend(),
    )


@router.post("/terminal/exec", response_model=TerminalExecResult, responses=_ERRORS)
async def exec_command(
    payload: TerminalExecRequest,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    return await _execute_once(payload, principal, db)


@router.post(
    "/terminal/exec/stream",
    responses={200: {"content": {"text/event-stream": {}}}, **_ERRORS},
)
async def stream_exec_command(
    payload: TerminalExecRequest,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
):
    async def worker(on_log: Callable[[ExecutorLogLine], None]) -> TerminalExecResult:
        db = SessionLocal()
        try:
            return await _execute_once(payload, principal, db, on_log=on_log)
        finally:
            db.close()

    return StreamingResponse(_stream_execution(worker), media_type="text/event-stream")


# ---------------------------------------------------------------- 会话模式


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

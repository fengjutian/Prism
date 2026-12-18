"""受控命令控制台接口（单次执行）。

不是任意 shell：命令先过白名单与字符校验，再逐 token 引用后交给隔离执行器。

- 单次执行（`POST /terminal/exec`）：每次一个独立容器，**命令之间不保留状态**。
- 会话模式（`/terminal/sessions/*`）在 `terminal_sessions.py`：命令之间共享同一个
  会话工作区，但仍然是白名单命令、仍然逐条审计、仍然有生命周期上限。
  默认关闭（`TERMINAL_SESSIONS_ENABLED`），没开时这些端点返回 404。
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

from fastapi import APIRouter, Depends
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
)
from app.services.audit.service import AuditService
from app.services.execution import terminal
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
                yield sse_event({"type": "error", "code": code, "message": message, "status": status})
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

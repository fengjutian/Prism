"""受控命令控制台接口。

不是任意 shell：命令先过白名单与字符校验，再逐 token 引用后交给隔离执行器。
每次执行都是一次独立的容器调用——**命令之间不保留工作区状态**（见 services/terminal.py）。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_principal, principal_actor, require_permission
from app.core.config import settings
from app.core.errors import AppError
from app.core.security import READ, WRITE_AGENTS, Principal
from app.schemas.dto import ErrorEnvelope
from app.schemas.terminal_dto import (
    TerminalCatalog,
    TerminalCommandRead,
    TerminalExecRequest,
    TerminalExecResult,
)
from app.services import terminal
from app.services.audit import AuditService

_ERRORS = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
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
    )


@router.post("/terminal/exec", response_model=TerminalExecResult, responses=_ERRORS)
async def exec_command(
    payload: TerminalExecRequest,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    try:
        name, run = await terminal.execute(
            payload.command, timeout_seconds=payload.timeout_seconds
        )
    except AppError as exc:
        AuditService(db).record(
            action="terminal.exec",
            actor=principal_actor(principal),
            resource="terminal",
            decision="deny",
            reason=exc.message[:200],
            detail={"command": payload.command[:200]},
        )
        db.commit()
        raise

    AuditService(db).record(
        action="terminal.exec",
        actor=principal_actor(principal),
        resource="terminal",
        decision="allow",
        reason=f"执行白名单命令 {name}",
        detail={
            "command": payload.command[:200],
            "status": run.status,
            "exit_code": run.exit_code,
            "duration_ms": run.duration_ms,
        },
    )
    db.commit()
    return TerminalExecResult(
        command=name,
        status=run.status,
        exit_code=run.exit_code,
        stdout=run.stdout,
        stderr=run.stderr,
        stdout_truncated=run.stdout_truncated,
        stderr_truncated=run.stderr_truncated,
        duration_ms=run.duration_ms,
        image=settings.executor_image,
    )

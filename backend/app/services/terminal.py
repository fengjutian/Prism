"""受控命令控制台（不是任意 shell）。

用户确认的范围：**白名单命令 + 每次独立容器 + 短超时 + 逐条审计**。
三个刻意取舍：

1. **不开长驻容器**：执行器模型是「一次调用一个容器」，本轮不改成会话协议；
   因此命令之间**不保留工作区状态**（每次都是干净的 /workspace）。
2. **不用 `sh -lc <用户原文>`**：先把输入 `shlex.split`，只允许白名单命令，
   再逐 token `shlex.quote` 拼回去。`; | & $ > <` 反引号与换行一律拒绝，
   避免把「控制台」变成 shell。
3. **镜像固定用 `EXECUTOR_IMAGE`**：不按用户输入选镜像，不挂宿主机可写目录。
"""

from __future__ import annotations

import re
import shlex

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.services.executor_client import ExecutorClient, ExecutorRun

MAX_COMMAND_CHARS = 500
MAX_TIMEOUT_SECONDS = 10.0
DEFAULT_TIMEOUT_SECONDS = 5.0

# 只读排查常用命令。刻意不含编辑器、解释器、包管理器与任何能写文件的命令。
ALLOWED_COMMANDS = (
    "pwd",
    "ls",
    "cat",
    "head",
    "tail",
    "wc",
    "grep",
    "find",
    "du",
    "df",
    "file",
    "stat",
    "sort",
    "uniq",
    "cut",
    "tr",
    "echo",
    "env",
    "uname",
    "whoami",
    "id",
    "date",
)

# 控制字符：出现任意一个就拒绝整条命令（不做「引号里算安全」的猜测）。
_FORBIDDEN = re.compile(r"[;&|`$><\n\r]")


def parse_command(command: str) -> tuple[str, str]:
    """校验并返回 (白名单命令名, 逐 token 引用后的命令串)。"""
    text = (command or "").strip()
    if not text:
        raise AppError(ErrorCode.VALIDATION_ERROR, "命令不能为空", status_code=422)
    if len(text) > MAX_COMMAND_CHARS:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"命令超过 {MAX_COMMAND_CHARS} 字符",
            status_code=422,
        )
    if _FORBIDDEN.search(text):
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "命令里不允许出现 ; & | ` $ > < 或换行（不做任意 shell）",
            status_code=422,
        )
    try:
        argv = shlex.split(text)
    except ValueError as exc:
        raise AppError(ErrorCode.VALIDATION_ERROR, "命令无法解析（引号不匹配）", status_code=422) from exc
    if not argv:
        raise AppError(ErrorCode.VALIDATION_ERROR, "命令不能为空", status_code=422)

    name = argv[0].rsplit("/", 1)[-1]
    if name not in ALLOWED_COMMANDS:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"命令 {name!r} 不在白名单内；允许：{', '.join(ALLOWED_COMMANDS)}",
            status_code=422,
        )
    return name, " ".join(shlex.quote(token) for token in argv)


def clamp_timeout(value: float | None) -> float:
    if value is None:
        return DEFAULT_TIMEOUT_SECONDS
    return max(0.5, min(float(value), MAX_TIMEOUT_SECONDS))


async def execute(command: str, *, timeout_seconds: float | None = None) -> tuple[str, ExecutorRun]:
    name, quoted = parse_command(command)
    run = await ExecutorClient().run(
        tool_name="terminal.exec",
        runtime="shell",
        command=quoted,
        image=settings.executor_image,
        timeout_seconds=clamp_timeout(timeout_seconds),
    )
    return name, run


__all__ = [
    "ALLOWED_COMMANDS",
    "MAX_COMMAND_CHARS",
    "MAX_TIMEOUT_SECONDS",
    "clamp_timeout",
    "execute",
    "parse_command",
]

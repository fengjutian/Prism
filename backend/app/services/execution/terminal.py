"""受控命令控制台（不是任意 shell）。

用户确认的范围：**白名单命令 + 每次独立容器 + 短超时 + 逐条审计**。
三个刻意取舍：

1. **不开长驻容器**：执行器模型是「一次调用一个容器」，本轮不改成会话协议；
   因此命令之间**不保留工作区状态**（每次都是干净的 /workspace）。
2. **不用 `sh -lc <用户原文>`**：先把输入 `shlex.split`，只允许白名单命令，
   再逐 token `shlex.quote` 拼回去。`; | & $ > <` 反引号与换行一律拒绝，
   避免把「控制台」变成 shell。
3. **镜像固定用 `EXECUTOR_IMAGE`**：不按用户输入选镜像，不挂宿主机可写目录。

会话模式（命令之间共享工作区）在 services/execution/terminal_sessions.py，
它复用本模块的白名单与参数引用，**不重复实现校验**。

宿主直跑（`TERMINAL_LOCAL_ENABLED=true`，**没有容器隔离**）在
services/execution/terminal_local.py：它复用这里的校验，只额外拒绝
`find` / 绝对路径 / `..`，并由本模块决定走哪条后端。
"""

from __future__ import annotations

import re
import shlex
import shutil
import tempfile
from collections.abc import Callable
from pathlib import Path

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.services.execution import terminal_local
from app.services.execution.executor_client import ExecutorClient, ExecutorLogLine, ExecutorRun

# 终端一次执行的结果：容器执行器或宿主直跑，调用方只读那六个字段。
CommandRun = ExecutorRun | terminal_local.HostRun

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

# **危险选项**：白名单里的命令本身只读，但某些选项会让它们「替我们干别的」。
#
# `find . -exec touch pwned +` 里没有任何被禁字符（; & | ` $ > < 换行），
# 但 find 会去执行 touch —— 白名单就这样失效了。同理 `sort -o out` 会写文件。
#
# 这里按命令分别列出，因为「哪些选项危险」取决于命令本身：
# `grep -e` 是选模式，`sort -o` 是写文件。
_FORBIDDEN_OPTIONS: dict[str, tuple[str, ...]] = {
    # find 的谓词：
    #   -exec / -execdir / -ok / -okdir  → 执行任意程序；
    #   -delete                          → 删文件；
    #   -fprintf / -fprint / -fls        → 写文件。
    "find": (
        "-exec",
        "-execdir",
        "-ok",
        "-okdir",
        "-delete",
        "-fprintf",
        "-fprint",
        "-fls",
    ),
    # sort 的 -o / --output → 写文件。
    "sort": ("-o", "--output"),
}


def split_argv(command: str) -> list[str]:
    """长度 / 控制字符 / 引号校验，并把命令拆成 argv。

    **不做白名单判定** —— 会话模式要先认出 `cd`（它由会话自己处理，
    不进容器），所以拆分与白名单必须分开。
    """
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
    return argv


def forbidden_option(name: str, argv: list[str]) -> str | None:
    """返回命中的危险选项名；没有命中返回 None。

    匹配三种写法：

    - 独立 token：``find . -exec``
    - 长选项带值：``sort --output=out``
    - 短选项连写值：``sort -oout``

    只看 ``argv[1:]``——``argv[0]`` 是命令本身。
    """
    rules = _FORBIDDEN_OPTIONS.get(name)
    if not rules:
        return None
    for token in argv[1:]:
        head = token.split("=", 1)[0]
        for rule in rules:
            if token == rule or head == rule:
                return rule
            # 短选项允许把值连写在后面（sort -oFILE）。
            if not rule.startswith("--") and len(rule) == 2 and token.startswith(rule) and len(token) > 2:
                return rule
    return None


def validate_argv(argv: list[str]) -> str:
    """白名单 + 危险选项校验，返回命令名。

    调用方已经拆好 argv（会话模式要先认出 `cd`），所以拆分与校验分开。
    """
    name = argv[0].rsplit("/", 1)[-1]
    if name not in ALLOWED_COMMANDS:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"命令 {name!r} 不在白名单内；允许：{', '.join(ALLOWED_COMMANDS)}",
            status_code=422,
        )
    hit = forbidden_option(name, argv)
    if hit is not None:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"命令 {name} 不允许选项 {hit}（只读命令不得执行程序或写文件）",
            status_code=422,
        )
    return name


def quote(argv: list[str]) -> str:
    """逐 token 引用后拼回一条命令串（只给执行器的 shell runtime 用）。"""
    return " ".join(shlex.quote(token) for token in argv)


def parse_command(command: str) -> tuple[str, str]:
    """校验并返回 (白名单命令名, 逐 token 引用后的命令串)。"""
    argv = split_argv(command)
    return validate_argv(argv), quote(argv)


def clamp_timeout(value: float | None) -> float:
    if value is None:
        return DEFAULT_TIMEOUT_SECONDS
    return max(0.5, min(float(value), MAX_TIMEOUT_SECONDS))


def active_backend() -> str:
    """终端当前使用的执行后端（部署属性，不是每条命令可选的）。

    宿主直跑是**显式选择**：`TERMINAL_LOCAL_ENABLED=true` 时优先于执行器，
    否则一律走容器执行器（关着时执行器没启用就返回 501，不静默降级）。
    """
    return "host" if terminal_local.enabled() else "executor"


async def execute(
    command: str,
    *,
    timeout_seconds: float | None = None,
    on_log: Callable[[ExecutorLogLine], None] | None = None,
    before_execute: Callable[[str], None] | None = None,
) -> tuple[str, CommandRun]:
    argv = split_argv(command)
    name = validate_argv(argv)
    timeout = clamp_timeout(timeout_seconds)

    if terminal_local.enabled():
        terminal_local.validate(argv)
        if before_execute is not None:
            before_execute(name)
        # 与容器模式同款语义：每条命令一个干净目录，跑完即删。
        workspace = Path(tempfile.mkdtemp(prefix="agent-terminal-", dir=settings.executor_workdir or None))
        try:
            run: CommandRun = await terminal_local.run(argv, cwd=workspace, timeout_seconds=timeout, on_log=on_log)
        finally:
            shutil.rmtree(workspace, ignore_errors=True)
        return name, run

    if before_execute is not None:
        before_execute(name)
    run = await ExecutorClient().run(
        tool_name="terminal.exec",
        runtime="shell",
        command=quote(argv),
        image=settings.executor_image,
        timeout_seconds=timeout,
        on_log=on_log,
    )
    return name, run


__all__ = [
    "ALLOWED_COMMANDS",
    "CommandRun",
    "MAX_COMMAND_CHARS",
    "MAX_TIMEOUT_SECONDS",
    "active_backend",
    "clamp_timeout",
    "execute",
    "forbidden_option",
    "parse_command",
    "quote",
    "split_argv",
    "validate_argv",
]

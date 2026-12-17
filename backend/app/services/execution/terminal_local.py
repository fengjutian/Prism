"""终端宿主直跑后端（**非隔离**，默认关闭）。

终端默认把命令交给容器执行器（`executor_client.py`）。本模块提供一条**显式**的
降级路径：运维打开 `TERMINAL_LOCAL_ENABLED` 之后，命令直接以**后端进程的身份**
在宿主机上执行，不再经过 Docker。

## 为什么单独一个模块

隔离能力不是「顺便关掉」的：容器模式的安全来自四层（白名单、最小镜像、
`--network none`、资源限制）。宿主模式只剩第一层，所以额外的约束必须写清楚、
只写在一处：

- 白名单、控制字符、危险选项与容器模式**完全一致**（复用 `terminal.py`，不另写一套）；
- 额外拒绝 `find`（能遍历宿主全盘）、绝对路径、`..` 与 `~` 引用；
- `cwd` 固定在会话 / 临时工作区，相对路径无法离开工作区；
- 环境变量只给最小集合（PATH / HOME / TMP / 语言），不透传宿主环境；
- 输出按 `EXECUTOR_MAX_OUTPUT_BYTES` 截断，超时强杀进程。

## 明确没有的隔离

没有进程、文件系统、网络边界。绝对路径被拒绝只能拦住「直接伸手」——
`env` / `whoami` / `id` 仍然会暴露宿主身份，命令也仍然能读工作区里的一切。
**只适合个人开发机**；多租户或企业部署应继续用容器执行器。
"""

from __future__ import annotations

import asyncio
import codecs
import contextlib
import os
import re
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.services.execution.executor_client import (
    BINARY_OUTPUT_NOTICE,
    LOG_TRUNCATED_NOTICE,
    ExecutorLogLine,
)

# 宿主上禁用的命令：`find` 能遍历整个文件系统，白名单挡不住「读所有文件」。
LOCAL_DENIED_COMMANDS = frozenset({"find"})

_WINDOWS_DRIVE = re.compile(r"^[A-Za-z]:")
_READ_CHUNK = 64 * 1024


@dataclass(frozen=True)
class HostRun:
    """一次宿主执行的结果。

    字段与 `ExecutorRun` 对齐到调用方真正用到的那几个：终端的两种模式都只读
    status / exit_code / stdout / stderr / 截断标记 / 耗时，不需要产物与工作区。
    """

    status: str
    exit_code: int | None
    stdout: str
    stderr: str
    stdout_truncated: bool
    stderr_truncated: bool
    duration_ms: int


def enabled() -> bool:
    """宿主直跑是否被显式打开。关着时调用方必须继续走执行器。"""
    return bool(settings.terminal_local_enabled)


def _git_coreutils_dir() -> Path | None:
    """Windows：从 PATH 上的 `git.exe` 推出 Git for Windows 的 `usr/bin`。

    宿主模式需要真正的可执行文件（没有 shell，`ls` 不能是 PowerShell 的别名）。
    Git for Windows 自带整套 coreutils，且只要装了 Git 就一定在同一个安装目录下，
    所以这里做一次自动识别；用户仍可用 `TERMINAL_LOCAL_PATH` 覆盖。
    """
    if os.name != "nt":
        return None
    git = shutil.which("git")
    if not git:
        return None
    candidate = Path(git).resolve().parent.parent / "usr" / "bin"
    return candidate if candidate.is_dir() else None


def search_path() -> str:
    """宿主执行用的 PATH：配置的额外目录 > 自动识别的 Git coreutils > 继承的 PATH。"""
    parts = [item for item in (settings.terminal_local_path or "").split(os.pathsep) if item.strip()]
    if not parts:
        coreutils = _git_coreutils_dir()
        if coreutils is not None:
            parts.append(str(coreutils))
    inherited = os.environ.get("PATH", "")
    if inherited:
        parts.append(inherited)
    return os.pathsep.join(parts)


def build_env(workspace: Path) -> dict[str, str]:
    """构造子进程环境变量：**不透传宿主环境**（密钥、代理、会话令牌都留在后端进程里）。

    `TEMP` / `TMP` / `TMPDIR` 刻意**不**指向工作区：Git for Windows 的 MSYS
    运行时会把 `%TEMP%` 挂成 `/tmp`，一旦工作区等于 TEMP，`pwd` 就会给出
    `/tmp` 这种误导性结果。这三个变量沿用宿主值（不含敏感信息）。
    """
    env = {
        "PATH": search_path(),
        "HOME": str(workspace),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
    }
    for key in ("TEMP", "TMP", "TMPDIR"):
        value = os.environ.get(key)
        if value:
            env[key] = value
    if os.name == "nt":
        # Windows 上没有这几个变量，部分程序（含 Git 自带的 coreutils）会起不来。
        for key in ("SystemRoot", "SYSTEMROOT", "PATHEXT", "COMSPEC"):
            value = os.environ.get(key)
            if value:
                env[key] = value
    return env


def _path_candidates(token: str) -> list[str]:
    """一个 token 里可能被当成路径的几段。

    除了整个 token，还要看两处**连写**：`--file=/etc/passwd` 的值，以及
    `grep -f../secret` 这种短选项后面直接跟的路径（coreutils 会把 `../secret`
    当成 `-f` 的参数，只看整个 token 就漏了）。
    """
    values = [token]
    if token.startswith("-"):
        if "=" in token:
            values.append(token.split("=", 1)[1])
        stripped = token.lstrip("-")
        index = 0
        while index < len(stripped) and stripped[index].isalpha():
            index += 1
        if index:
            values.append(stripped[index:])
    return values


def _check_path(value: str) -> str | None:
    normalized = value.replace("\\", "/")
    if _WINDOWS_DRIVE.match(normalized) or normalized.startswith("/"):
        return "绝对路径"
    if normalized == "~" or normalized.startswith("~/"):
        return "家目录引用（~）"
    if ".." in normalized.split("/"):
        return "上级目录（..）"
    return None


def _path_violation(token: str) -> str | None:
    """判断一个 token 是否指向工作区之外；返回人类可读的原因。"""
    for value in _path_candidates(token):
        violation = _check_path(value)
        if violation is not None:
            return violation
    return None


def validate(argv: list[str]) -> None:
    """宿主模式独有的校验。

    在 `terminal.split_argv` + `terminal.validate_argv` 之后调用：白名单与危险
    选项已经过了，这里只补「容器能兜住、宿主兜不住」的那几条。
    """
    name = argv[0].rsplit("/", 1)[-1]
    if name in LOCAL_DENIED_COMMANDS:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "宿主模式下禁用 find：它会遍历后端机器的整个文件系统",
            status_code=422,
        )
    for token in argv[1:]:
        violation = _path_violation(token)
        if violation is not None:
            shown = token[:80]
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                f"宿主模式不接受{violation}：{shown}（命令只能访问工作区内的相对路径）",
                status_code=422,
            )


def resolve(command: str) -> str:
    """把命令名解析成宿主上的真实可执行文件路径。

    不做 shell 解释、也不依赖 PATH 里的同名脚本：找不到就明确报错，
    而不是让 CreateProcess 在别处（比如当前目录）找到别的东西。
    """
    found = shutil.which(command, path=search_path())
    if found:
        return found
    raise AppError(
        ErrorCode.EXECUTOR_NOT_AVAILABLE,
        f"宿主上找不到命令 {command}：请安装 GNU coreutils 并确保它在 PATH 中"
        "（Windows 可设置 TERMINAL_LOCAL_PATH 指向 Git 的 usr\\bin）",
        status_code=501,
    )


# 与 executor_client 同款：每个事件循环一个信号量，跨循环复用会出问题。
_semaphores: dict[int, asyncio.Semaphore] = {}


def _semaphore() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    semaphore = _semaphores.get(id(loop))
    if semaphore is None:
        semaphore = asyncio.Semaphore(max(1, settings.executor_max_concurrency))
        _semaphores[id(loop)] = semaphore
    return semaphore


async def _pump(
    stream: asyncio.StreamReader | None,
    buffer: bytearray,
    truncated: dict[str, bool],
    key: str,
    cap: int,
    on_log: Callable[[ExecutorLogLine], None] | None = None,
) -> None:
    """读干一条流，但**最多保留 cap 字节**。

    超限后仍然继续读（不读会让子进程把管道写满而卡住），只是不再追加。
    `on_log` 给了就按完整行实时吐出，行为与执行器的日志帧对齐。
    """
    if stream is None:
        return
    decoder = codecs.getincrementaldecoder("utf-8")("strict") if on_log is not None else None
    pending = ""
    binary = False
    logged = 0
    notified = False

    def emit(text: str) -> None:
        nonlocal logged, notified
        if on_log is None:
            return
        if logged >= cap:
            if not notified:
                on_log(ExecutorLogLine(stream=key, text=LOG_TRUNCATED_NOTICE))
                notified = True
            return
        raw = text.encode("utf-8")
        if logged + len(raw) > cap:
            remaining = cap - logged
            on_log(ExecutorLogLine(stream=key, text=raw[:remaining].decode("utf-8", "ignore")))
            logged = cap
            if not notified:
                on_log(ExecutorLogLine(stream=key, text=LOG_TRUNCATED_NOTICE))
                notified = True
            return
        on_log(ExecutorLogLine(stream=key, text=text))
        logged += len(raw)

    while True:
        chunk = await stream.read(_READ_CHUNK)
        if not chunk:
            break
        room = cap - len(buffer)
        if room > 0:
            buffer.extend(chunk[:room])
        if len(chunk) > room:
            truncated[key] = True
        if on_log is not None and decoder is not None and not binary:
            try:
                text = decoder.decode(chunk)
            except UnicodeDecodeError:
                binary = True
                pending = ""
                emit(BINARY_OUTPUT_NOTICE)
            else:
                pending += text
                while "\n" in pending:
                    line, _, pending = pending.partition("\n")
                    emit(line.rstrip("\r"))
    if on_log is not None and decoder is not None and not binary:
        try:
            tail = decoder.decode(b"", final=True)
        except UnicodeDecodeError:
            emit(BINARY_OUTPUT_NOTICE)
        else:
            pending += tail
            if pending:
                emit(pending.rstrip("\r"))


def _decode(raw: bytes) -> str:
    """解码输出；含替换字符时按二进制处理，绝不把乱码塞回调用方。"""
    text = raw.decode("utf-8", "replace")
    if "\ufffd" in text:
        return BINARY_OUTPUT_NOTICE
    return text


async def run(
    argv: list[str],
    *,
    cwd: Path,
    timeout_seconds: float,
    on_log: Callable[[ExecutorLogLine], None] | None = None,
) -> HostRun:
    """在宿主上执行一次 argv（**不经 shell**），cwd 固定在工作区。

    `cwd` 先 `resolve()`：Windows 上临时目录常是 8.3 短名
    （`CHARLE~1.FEN`），Git 自带的 coreutils 解析这种路径会退化成 `/tmp`，
    让 `pwd` 给出误导性结果。解析成真实长路径后再交给子进程。
    """
    executable = resolve(argv[0])
    workspace = Path(cwd).resolve()
    cap = max(1024, int(settings.executor_max_output_bytes))
    env = build_env(workspace)
    started = time.monotonic()

    async with _semaphore():
        try:
            process = await asyncio.create_subprocess_exec(
                executable,
                *argv[1:],
                cwd=str(workspace),
                env=env,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except OSError as exc:
            detail = exc.strerror or str(exc)
            raise AppError(
                ErrorCode.EXECUTOR_ERROR,
                f"宿主命令启动失败：{detail}",
                status_code=500,
            ) from exc

        buffers: dict[str, bytearray] = {"stdout": bytearray(), "stderr": bytearray()}
        truncated: dict[str, bool] = {"stdout": False, "stderr": False}
        pumps = [
            asyncio.create_task(_pump(process.stdout, buffers["stdout"], truncated, "stdout", cap, on_log)),
            asyncio.create_task(_pump(process.stderr, buffers["stderr"], truncated, "stderr", cap, on_log)),
        ]
        timed_out = False
        exit_code: int | None = None
        try:
            await asyncio.wait_for(asyncio.gather(*pumps), timeout_seconds)
            exit_code = await asyncio.wait_for(process.wait(), max(1.0, settings.executor_grace_seconds))
        except TimeoutError:
            timed_out = True
            for task in pumps:
                task.cancel()
            with contextlib.suppress(ProcessLookupError):
                process.kill()
            with contextlib.suppress(TimeoutError, ProcessLookupError):
                await asyncio.wait_for(process.wait(), 5)
        finally:
            for task in pumps:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*pumps, return_exceptions=True)

    duration_ms = int((time.monotonic() - started) * 1000)
    stdout = _decode(bytes(buffers["stdout"]))
    stderr = _decode(bytes(buffers["stderr"]))
    if timed_out:
        return HostRun(
            status="timeout",
            exit_code=None,
            stdout=stdout,
            stderr=stderr,
            stdout_truncated=truncated["stdout"],
            stderr_truncated=truncated["stderr"],
            duration_ms=duration_ms,
        )
    if exit_code is None:
        exit_code = process.returncode
    status = "succeeded" if exit_code == 0 else "failed"
    return HostRun(
        status=status,
        exit_code=exit_code,
        stdout=stdout,
        stderr=stderr,
        stdout_truncated=truncated["stdout"],
        stderr_truncated=truncated["stderr"],
        duration_ms=duration_ms,
    )


__all__: list[str] = [
    "HostRun",
    "LOCAL_DENIED_COMMANDS",
    "build_env",
    "enabled",
    "resolve",
    "run",
    "search_path",
    "validate",
]

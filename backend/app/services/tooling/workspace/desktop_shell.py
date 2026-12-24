"""Desktop shell execution requires a server-side selection and an exact approval snapshot."""

from __future__ import annotations

import asyncio
import json
import locale
import os
import subprocess
import sys
from pathlib import Path

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.models.entities import Agent
from app.services.tooling.workspace import shell
from app.services.tooling.workspace.local_directory import authorized_local_directory

MODES = {"local", "native"}
SNAPSHOT = "_prism_shell"


def unavailable() -> AppError:
    return AppError(
        ErrorCode.EXECUTOR_NOT_AVAILABLE,
        "桌面 Shell 执行器或系统沙箱不可用，请检查安装和平台支持。",
        status_code=503,
    )


def changed() -> AppError:
    return AppError(ErrorCode.POLICY_DENIED, "命令尚未审批或执行环境已变更，请重新提交命令。", status_code=403)


def binary_path() -> Path:
    bundle = getattr(sys, "_MEIPASS", None)
    if getattr(sys, "frozen", False) and os.environ.get("OAOS_DESKTOP_MANAGED") == "1" and bundle:
        return Path(bundle) / ("prism-shell.exe" if os.name == "nt" else "prism-shell")
    return Path(settings.desktop_shell_command)


def available(mode: str) -> bool:
    binary = binary_path()
    if not binary.is_absolute() or not binary.is_file() or not os.access(binary, os.X_OK):
        return False
    if mode == "local" or sys.platform == "win32":
        return True
    program = {"linux": "/usr/bin/bwrap", "darwin": "/usr/bin/sandbox-exec"}.get(sys.platform)
    return bool(program and os.access(program, os.X_OK))


def context(db: Session, agent_id: str | None) -> dict | None:
    config = shell.shell_config(db, agent_id)
    mode = config.get("mode")
    if mode not in MODES:
        return None
    if not agent_id or not shell.valid_grant(db.get(Agent, agent_id), config):
        raise shell.edit_required_error()
    if not available(mode):
        raise unavailable()
    root = authorized_local_directory(config["grant"])
    if root.resolve(strict=True) != root:
        raise shell.edit_required_error()
    if not config.get("revision"):
        raise changed()
    return {"mode": mode, "cwd": str(root), "revision": config["revision"]}


def description(mode: str) -> str:
    interpreter = "Windows cmd.exe /d /s /c" if os.name == "nt" else "/bin/sh -c"
    scope = (
        "Host access including files outside the project and network."
        if mode == "local"
        else "OS sandbox. No network. Only the project and OS-permitted resources are accessible."
    )
    return f"Run {interpreter} in the authorized project. {scope} Each command requires human approval."


def environment() -> dict[str, str]:
    keys = (
        "PATH",
        "SystemRoot",
        # MSVC discovery by rustc needs Windows installation roots even when
        # the developer command prompt is not active.
        "ProgramFiles",
        "ProgramFiles(x86)",
        "ProgramW6432",
        "ProgramData",
        "PROCESSOR_ARCHITECTURE",
        "WINDIR",
        "ComSpec",
        "PATHEXT",
        "TEMP",
        "TMP",
        "TMPDIR",
        "LANG",
        "LC_ALL",
        "HOME",
        "USERPROFILE",
        "LOCALAPPDATA",
        "APPDATA",
    )
    return {key: os.environ[key] for key in keys if key in os.environ}


async def capture(stream: asyncio.StreamReader, limit: int) -> tuple[str, bool]:
    data = bytearray()
    while chunk := await stream.read(8192):
        data.extend(chunk[: max(0, limit + 1 - len(data))])
    raw = bytes(data[:limit])
    try:
        return raw.decode(), len(data) > limit
    except UnicodeDecodeError:
        return raw.decode(locale.getencoding(), errors="replace"), len(data) > limit


async def execute(db: Session, agent_id: str, command: str, approved: dict | None, timeout: float) -> dict:
    current = context(db, agent_id)
    if not approved or not current or current != approved:
        raise changed()
    if not command.strip() or "\0" in command or len(command.encode()) > 32768:
        raise AppError(ErrorCode.TOOL_ARGUMENTS_INVALID, "无效或过长的桌面命令", status_code=422)
    if current["mode"] == "native":
        grant = shell.shell_config(db, agent_id)["grant"]
        await asyncio.to_thread(shell.checked_root, grant)
    return await run_process(current, command, timeout)


async def probe(mode: str, grant: str) -> None:
    root = await asyncio.to_thread(shell.checked_root if mode == "native" else authorized_local_directory, grant)
    if root.resolve(strict=True) != root:
        raise shell.edit_required_error()
    result = await run_process({"mode": mode, "cwd": str(root)}, "echo prism-shell-ready", 5)
    if result["stdout"].strip() != "prism-shell-ready":
        raise unavailable()


async def run_process(current: dict, command: str, timeout: float) -> dict:
    request = {
        "mode": current["mode"],
        "cwd": current["cwd"],
        "command": command,
        "timeout_ms": max(1, min(int(timeout * 1000), 600000)),
    }
    loop = asyncio.get_running_loop()
    started = loop.time()
    try:
        proc = await asyncio.create_subprocess_exec(
            str(binary_path()),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=environment(),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
        )
    except OSError as exc:
        raise unavailable() from exc
    assert proc.stdin and proc.stdout and proc.stderr
    try:
        proc.stdin.write((json.dumps(request, ensure_ascii=False) + "\n").encode())
        await proc.stdin.drain()
        limit = settings.executor_max_output_bytes
        async with asyncio.timeout(timeout + 10):
            (out, ot), (err, et), code = await asyncio.gather(
                capture(proc.stdout, limit), capture(proc.stderr, limit), proc.wait()
            )
    except (TimeoutError, BrokenPipeError, ConnectionResetError) as exc:
        raise AppError(ErrorCode.TOOL_TIMEOUT, "桌面命令超时或执行器连接中断", status_code=504) from exc
    finally:
        proc.stdin.close()
        if proc.returncode is None:
            try:
                await asyncio.wait_for(proc.wait(), 3)
            except TimeoutError:
                proc.kill()
                await proc.wait()
    if code == 124:
        raise AppError(ErrorCode.TOOL_TIMEOUT, "桌面命令超时或执行器连接中断", status_code=504)
    if code:
        detail = (err or out or str(code))[:2048]
        raise AppError(ErrorCode.TOOL_EXECUTION_FAILED, f"桌面命令执行失败：{detail}", status_code=502)
    return {
        "exit_code": code,
        "stdout": out,
        "stderr": err,
        "stdout_truncated": ot,
        "stderr_truncated": et,
        "duration_ms": int((loop.time() - started) * 1000),
        "artifacts": [],
        "mode": current["mode"],
    }

"""终端会话（交互式终端）：进程内注册表 + 会话级可写工作区。

单次执行（`services/execution/terminal.py`）的语义是「提交 → 跑完 → 销毁容器」：
每次命令都起一个干净容器，命令之间什么都不保留。会话模式补上的是这一块：
**命令之间共享同一个工作区目录**，并给这个目录一个生命周期。

## 会话是什么

- 一个**会话级临时目录**（宿主上的 `mkdtemp`），容器内挂到 `/workspace` 且 `:rw`；
- 一份会话状态：当前目录、命令计数、最近若干条命令的结果；
- 一条生命周期：硬 TTL + 空闲回收 + 每租户会话数上限 + 命令条数上限。

## 刻意不做的事

- **不做任意 shell**：仍然只跑 `terminal.py` 里的白名单命令，
  参数引用与危险选项校验全部复用，不在这里重写一遍。
- **不挂宿主机目录**：工作区是后端自己建的临时目录，会话结束即删。
  它不是「宿主可写挂载」——没有用户指定的路径，也没有跨会话的持久化。
- **不做人在环审批**：调用方已经拿到 `write:agents`；命令本身是只读白名单，
  能写的东西只有这个会话自己的临时工作区。审批带来的收益抵不上它的摩擦。
- **不建表**：会话是**进程内**状态，后端重启即失效。
  这与 `run_stream.RunHub` 是同一个先例——刻意不假装支持多实例。
"""

from __future__ import annotations

import asyncio
import logging
import os
import shlex
import shutil
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from uuid import uuid4

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.services.execution import terminal, terminal_local
from app.services.execution.executor_client import ExecutorClient, ExecutorLogLine

logger = logging.getLogger(__name__)

SESSION_PREFIX = "term_"
# 容器内工作区的挂载点（Rust 侧 docker.rs 固定挂到 /workspace）。
CONTAINER_WORKSPACE = "/workspace"
# 内存里保留的最近命令条数（每条只留截断后的输出）。
HISTORY_LIMIT = 50
# 历史里每段输出保留的最大字符数。
HISTORY_TEXT_LIMIT = 2000


@dataclass
class TerminalSession:
    """一个终端会话。**只存在于进程内存里**，不落库。"""

    id: str
    tenant_id: str
    workspace_dir: Path
    cwd: str = ""  # 相对工作区根的 POSIX 路径；"" 表示根
    created_at: float = 0.0
    last_active_at: float = 0.0
    commands: int = 0
    history: list[dict] = field(default_factory=list)

    def touch(self) -> None:
        self.last_active_at = time.time()

    def record(self, entry: dict) -> None:
        self.history.append(entry)
        if len(self.history) > HISTORY_LIMIT:
            del self.history[: len(self.history) - HISTORY_LIMIT]

    def expired(self, now: float | None = None) -> bool:
        now = time.time() if now is None else now
        ttl = max(1, settings.terminal_session_ttl_seconds)
        idle = max(1, settings.terminal_session_idle_seconds)
        if now - self.created_at >= ttl:
            return True
        return now - self.last_active_at >= idle


@dataclass(frozen=True)
class SessionCommandResult:
    """一条命令的结果（会话内）。"""

    command: str
    cwd: str
    status: str
    exit_code: int | None
    stdout: str
    stderr: str
    stdout_truncated: bool
    stderr_truncated: bool
    duration_ms: int


def _remove_workspace(session: TerminalSession) -> None:
    """删掉会话的工作区目录。失败只记日志——回收失败不该把请求变成 500。"""
    try:
        shutil.rmtree(session.workspace_dir, ignore_errors=True)
    except Exception:  # pragma: no cover - 防御性
        logger.warning(
            "failed to remove terminal session workspace",
            extra={"fields": {"session_id": session.id, "path": str(session.workspace_dir)}},
        )


def workspace_bytes(path: Path) -> int:
    """工作区占用的字节数（递归求和，忽略读不到的文件）。"""
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                continue
    return total


class TerminalSessionRegistry:
    """进程内会话注册表，按 (tenant_id, session_id) 索引。

    租户 id 是键的一部分：**跨租户拿不到别人的会话**，
    也不用在每个入口再写一遍租户检查。
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._sessions: dict[tuple[str, str], TerminalSession] = {}

    def sweep(self) -> int:
        """回收过期会话（硬 TTL 或空闲超时），返回回收数量。"""
        now = time.time()
        removed: list[TerminalSession] = []
        with self._lock:
            for key, session in list(self._sessions.items()):
                if session.expired(now):
                    removed.append(session)
                    self._sessions.pop(key, None)
        for session in removed:
            _remove_workspace(session)
        return len(removed)

    def create(self, tenant_id: str) -> TerminalSession:
        self.sweep()
        with self._lock:
            active = sum(1 for (t, _sid) in self._sessions if t == tenant_id)
            if active >= max(1, settings.terminal_session_max_per_tenant):
                raise AppError(
                    ErrorCode.CONFLICT,
                    f"本租户的终端会话数已达上限（{settings.terminal_session_max_per_tenant}）",
                    status_code=409,
                )
            workspace = Path(tempfile.mkdtemp(prefix="agent-session-", dir=settings.executor_workdir or None))
            (workspace / "output").mkdir(parents=True, exist_ok=True)
            now = time.time()
            session = TerminalSession(
                id=f"{SESSION_PREFIX}{uuid4().hex[:16]}",
                tenant_id=tenant_id,
                workspace_dir=workspace,
                created_at=now,
                last_active_at=now,
            )
            self._sessions[(tenant_id, session.id)] = session
            return session

    def get(self, tenant_id: str, session_id: str) -> TerminalSession | None:
        self.sweep()
        with self._lock:
            return self._sessions.get((tenant_id, session_id))

    def list(self, tenant_id: str) -> list[TerminalSession]:
        self.sweep()
        with self._lock:
            items = [s for (t, _sid), s in self._sessions.items() if t == tenant_id]
        return sorted(items, key=lambda s: s.created_at, reverse=True)

    def close(self, tenant_id: str, session_id: str) -> bool:
        with self._lock:
            session = self._sessions.pop((tenant_id, session_id), None)
        if session is None:
            return False
        _remove_workspace(session)
        return True

    def close_all(self) -> int:
        with self._lock:
            sessions = list(self._sessions.values())
            self._sessions.clear()
        for session in sessions:
            _remove_workspace(session)
        return len(sessions)


_registry = TerminalSessionRegistry()


def get_registry() -> TerminalSessionRegistry:
    return _registry


def require_enabled() -> None:
    """会话功能没开就当没有这些接口（404），不是 5xx。

    与工具目录同一个口径：默认关闭，开了才有。
    """
    if not settings.terminal_sessions_enabled:
        raise AppError(
            ErrorCode.NOT_FOUND,
            "终端会话功能未启用（需要 TERMINAL_SESSIONS_ENABLED=true）",
            status_code=404,
        )


def resolve_directory(session: TerminalSession, raw: str) -> str:
    """把 `cd` 的目标解析成「相对工作区根的 POSIX 路径」。

    越界（`..` 逃出去、绝对路径指向别处）一律拒绝；解析后的路径必须
    真实存在且是目录——工作区是宿主上的真实目录，所以这里能直接校验。
    """
    root = session.workspace_dir.resolve()
    if raw in ("", "."):
        return ""
    candidate = Path(raw) if raw.startswith("/") else (root / session.cwd / raw)
    resolved = candidate.resolve()
    if resolved != root and root not in resolved.parents:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "只能进入会话工作区内的目录",
            status_code=422,
        )
    if not resolved.is_dir():
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"目录不存在：{raw}",
            status_code=422,
        )
    return resolved.relative_to(root).as_posix()


def _truncate(text: str) -> str:
    if len(text) <= HISTORY_TEXT_LIMIT:
        return text
    return text[:HISTORY_TEXT_LIMIT] + "\n…（历史记录已截断）"


def _cd_target(session: TerminalSession, argv: list[str]) -> str:
    """校验 `cd` 的目标，返回「相对工作区根的 POSIX 路径」。

    只做校验，**不生效**——生效要等审计写完之后。
    """
    if len(argv) > 2:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "cd 只接受一个目录参数",
            status_code=422,
        )
    raw = argv[1] if len(argv) == 2 else ""
    return resolve_directory(session, raw)


def _cd_result(session: TerminalSession, target: str) -> SessionCommandResult:
    """`cd` 不进容器：它改的是会话状态。

    之所以不把 `cd` 加进白名单：白名单命令是「在容器里跑的只读命令」，
    而 `cd` 是会话自己的目录状态。两者混在一起会让单次执行模式出现
    一个「跑了也没用」的 `cd`。
    """
    session.cwd = target
    shown = session.cwd or "/"
    return SessionCommandResult(
        command="cd",
        cwd=session.cwd,
        status="succeeded",
        exit_code=0,
        stdout=f"{shown}\n",
        stderr="",
        stdout_truncated=False,
        stderr_truncated=False,
        duration_ms=0,
    )


async def execute_in_session(
    session: TerminalSession,
    command: str,
    *,
    timeout_seconds: float | None = None,
    before_execute: Callable[[], None] | None = None,
    on_log: Callable[[ExecutorLogLine], None] | None = None,
) -> SessionCommandResult:
    """在会话里执行一条命令。

    校验顺序（**先校验，后动手**）：

    1. 长度 / 控制字符 / 引号（`terminal.split_argv`）；
    2. 白名单与危险选项（`terminal.parse_command`）；
    3. 命令条数上限、工作区体积上限；
    4. **回调 `before_execute`** —— 调用方在这里写「允许执行」审计；
    5. 才进容器。

    第 4 步的回调是**先审计后执行**的落点：命令被拒时回调根本不会被调用，
    调用方据此写 deny；命令合法时审计先落库，再进容器。
    """
    argv = terminal.split_argv(command)
    name = argv[0].rsplit("/", 1)[-1]

    if name == "cd":
        # 先校验目标（越界/不存在 → 422），再审计，最后才让目录生效。
        target = _cd_target(session, argv)
        if before_execute is not None:
            before_execute()
        result = _cd_result(session, target)
        session.touch()
        session.commands += 1
        session.record(
            {
                "command": result.command,
                "cwd": result.cwd,
                "status": result.status,
                "exit_code": result.exit_code,
                "stdout": _truncate(result.stdout),
                "stderr": _truncate(result.stderr),
                "duration_ms": result.duration_ms,
                "at": time.time(),
            }
        )
        return result

    name = terminal.validate_argv(argv)
    if terminal_local.enabled():
        # 宿主模式独有的边界：find / 绝对路径 / `..` / `~` 一律拒绝。
        terminal_local.validate(argv)

    if session.commands >= max(1, settings.terminal_session_max_commands):
        raise AppError(
            ErrorCode.CONFLICT,
            f"本会话的命令数已达上限（{settings.terminal_session_max_commands}）",
            status_code=409,
        )
    used = workspace_bytes(session.workspace_dir)
    if used > max(1, settings.terminal_session_max_workspace_bytes):
        raise AppError(
            ErrorCode.CONFLICT,
            "会话工作区超过体积上限，请新建会话",
            status_code=409,
        )

    if before_execute is not None:
        before_execute()

    if terminal_local.enabled():
        # 宿主模式：cwd 直接交给子进程，不需要 `cd ... &&` 前缀（也没有容器路径）。
        run: terminal.CommandRun = await terminal_local.run(
            argv,
            cwd=session.workspace_dir / session.cwd if session.cwd else session.workspace_dir,
            timeout_seconds=terminal.clamp_timeout(timeout_seconds),
            on_log=on_log,
        )
    else:
        quoted = terminal.quote(argv)
        container_dir = CONTAINER_WORKSPACE
        if session.cwd:
            container_dir = f"{CONTAINER_WORKSPACE}/{session.cwd}"
        # cd 前缀是**我们**加的（路径来自会话状态，不是用户原文），
        # 用户原文仍然只经过白名单与逐 token 引用。
        full = f"cd {shlex.quote(container_dir)} && {quoted}"

        run = await ExecutorClient().run(
            tool_name="terminal.session.exec",
            runtime="shell",
            command=full,
            image=settings.executor_image,
            timeout_seconds=terminal.clamp_timeout(timeout_seconds),
            workspace_dir=session.workspace_dir,
            on_log=on_log,
        )

    result = SessionCommandResult(
        command=name,
        cwd=session.cwd,
        status=run.status,
        exit_code=run.exit_code,
        stdout=run.stdout,
        stderr=run.stderr,
        stdout_truncated=run.stdout_truncated,
        stderr_truncated=run.stderr_truncated,
        duration_ms=run.duration_ms,
    )
    session.touch()
    session.commands += 1
    session.record(
        {
            "command": result.command,
            "cwd": result.cwd,
            "status": result.status,
            "exit_code": result.exit_code,
            "stdout": _truncate(result.stdout),
            "stderr": _truncate(result.stderr),
            "duration_ms": result.duration_ms,
            "at": time.time(),
        }
    )
    return result


def list_files(session: TerminalSession) -> list[dict]:
    """列出会话工作区里的文件（相对路径 + 字节数）。

    只列文件与目录，不读内容——内容由终端命令自己看。
    """
    root = session.workspace_dir.resolve()
    entries: list[dict] = []
    for dirpath, dirnames, filenames in os.walk(root):
        for name in sorted(dirnames):
            path = Path(dirpath) / name
            entries.append(
                {
                    "path": path.relative_to(root).as_posix(),
                    "size": 0,
                    "is_dir": True,
                }
            )
        for name in sorted(filenames):
            path = Path(dirpath) / name
            try:
                size = path.stat().st_size
            except OSError:
                size = 0
            entries.append(
                {
                    "path": path.relative_to(root).as_posix(),
                    "size": size,
                    "is_dir": False,
                }
            )
    entries.sort(key=lambda item: item["path"])
    return entries


async def terminal_session_sweep_loop(interval: float = 30.0) -> None:
    """后台回收循环：没有 API 调用时也要把过期会话的工作区删掉。"""
    while True:
        await asyncio.sleep(interval)
        try:
            removed = get_registry().sweep()
        except asyncio.CancelledError:
            raise
        except Exception:  # pragma: no cover - 防御性
            logger.exception("terminal session sweep failed")
            continue
        if removed:
            logger.info(
                "terminal sessions swept",
                extra={"fields": {"removed": removed}},
            )


__all__ = [
    "CONTAINER_WORKSPACE",
    "SESSION_PREFIX",
    "SessionCommandResult",
    "TerminalSession",
    "TerminalSessionRegistry",
    "execute_in_session",
    "get_registry",
    "list_files",
    "require_enabled",
    "resolve_directory",
    "terminal_session_sweep_loop",
    "workspace_bytes",
]

"""Server-owned shell settings. No paths or mount flags come from tool arguments."""

from __future__ import annotations

import os
import stat
import sys
from pathlib import Path
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.tenancy import DEFAULT_TENANT, current_tenant
from app.models.entities import Agent, AgentToolConfig
from app.services.tooling.workspace.local_directory import authorized_local_directory, local_directory_grant_key

Mode = Literal["disabled", "isolated", "workspace", "local", "native"]
Runtime = Literal["node", "python"]
CONFIG_KEY = "shell.exec"


def edit_required_error() -> AppError:
    return AppError(
        ErrorCode.POLICY_DENIED, "请先授予当前工作目录编辑权限，目录变更后需重新确认 Shell 模式。", status_code=403
    )


def disabled_error() -> AppError:
    return AppError(ErrorCode.POLICY_DENIED, "此 Agent 已禁止执行 Shell 命令。", status_code=403)


def offline_error() -> AppError:
    return AppError(
        ErrorCode.POLICY_DENIED,
        "工作目录 Shell 需要禁网的 Docker 或 gVisor 执行器，且不允许额外挂载。",
        status_code=403,
    )


def shell_row(db: Session, agent_id: str) -> AgentToolConfig | None:
    return db.scalar(select(AgentToolConfig).filter_by(agent_id=agent_id, tool_name=CONFIG_KEY))


def _default_shell_mode() -> str:
    """Desktop installs default to the OS sandbox; servers keep Docker/gVisor.

    A desktop distribution either sets ``DESKTOP_SHELL_COMMAND`` (dev/custom
    deployment) or ships the bundled prism-shell sidecar. Without one of those,
    keep the historical isolated default so existing server deployments do not
    suddenly depend on a desktop helper.
    """
    if settings.desktop_shell_command and settings.desktop_shell_command.strip():
        return "native"
    if (
        getattr(sys, "frozen", False)
        and os.environ.get("OAOS_DESKTOP_MANAGED") == "1"
        and getattr(sys, "_MEIPASS", None)
    ):
        return "native"
    return "isolated"


def shell_config(db: Session, agent_id: str | None) -> dict:
    row = shell_row(db, agent_id) if agent_id else None
    return row.config if row else {"mode": _default_shell_mode(), "runtime": "node"}


def valid_grant(agent: Agent | None, config: dict) -> bool:
    return bool(
        current_tenant() == DEFAULT_TENANT
        and agent
        and agent.local_directory_access == "edit"
        and agent.local_directory_grant_key
        and agent.local_directory_grant_key == config.get("grant") == local_directory_grant_key(agent.id)
    )


def checked_root(grant: str) -> Path:
    root = authorized_local_directory(grant)
    try:
        if root.resolve(strict=True) != root or ":" in str(root)[len(root.anchor) :]:
            raise ValueError
        if sys.platform == "linux":
            # Docker bind mounts include subordinate mounts, even on the same device.
            prefix = (
                str(root)
                .replace("\\", "\\134")
                .replace(" ", "\\040")
                .replace("\t", "\\011")
                .replace("\n", "\\012")
                + "/"
            )
            if any(
                line.split()[4].startswith(prefix)
                for line in Path("/proc/self/mountinfo").read_text().splitlines()
            ):
                raise ValueError
        pending = [root]
        while pending:
            path = pending.pop()
            info = path.lstat()
            if getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0):
                raise ValueError
            if stat.S_ISDIR(info.st_mode):
                if path != root and os.path.ismount(path):
                    raise ValueError
                pending.extend(path.iterdir())
            elif stat.S_ISLNK(info.st_mode) and os.name == "posix":
                if (
                    path == root / "output"
                    or path.readlink().is_absolute()
                    or not path.resolve(strict=True).is_relative_to(root)
                ):
                    raise ValueError
            elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError
        if authorized_local_directory(grant) != root:
            raise ValueError
    except (OSError, RuntimeError, ValueError) as exc:
        raise AppError(
            ErrorCode.POLICY_DENIED, "工作目录包含不安全的链接、挂载点或特殊文件，无法挂载。", status_code=403
        ) from exc
    return root

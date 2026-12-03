"""Read regular UTF-8 files through a handle confined to the desktop folder."""

from __future__ import annotations

import os
import re
import stat
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.tenancy import DEFAULT_TENANT, current_tenant
from app.models.entities import ToolDefinition

TOOL_NAME = "local_directory.read"
MAX_BYTES = 128 * 1024
_WINDOWS_DEVICE = re.compile(r"(?i)^(?:con|conin\$|conout\$|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³])(?:\.|$)")


def ensure_local_directory_tool(db: Session) -> None:
    if not settings.local_directory_config_file or current_tenant() != DEFAULT_TENANT:
        return
    if db.scalar(select(ToolDefinition.id).where(ToolDefinition.name == TOOL_NAME)):
        return
    db.add(ToolDefinition(
        name=TOOL_NAME,
        description="Read a UTF-8 text file from the authorized local directory, using a relative path.",
        execution_type="builtin",
        enabled=True,
        read_only=True,
        timeout_seconds=10.0,
        input_schema={
            "type": "object",
            "properties": {"path": {"type": "string", "minLength": 1, "maxLength": 1024}},
            "required": ["path"],
            "additionalProperties": False,
        },
    ))
    db.flush()


def _windows_final_path(fd: int) -> str:
    import ctypes
    import msvcrt
    from ctypes import wintypes

    get_path = ctypes.WinDLL("kernel32", use_last_error=True).GetFinalPathNameByHandleW
    get_path.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD]
    get_path.restype = wintypes.DWORD
    buf = ctypes.create_unicode_buffer(32768)
    size = get_path(msvcrt.get_osfhandle(fd), buf, len(buf), 0)
    if not 0 < size < len(buf):
        raise OSError("Cannot resolve file handle")
    return buf.value


def _open_file(root: Path, parts: list[str]) -> int:
    if os.name == "nt":
        # Read only after the OS resolves the opened handle. Reject junctions,
        # symlinks, and aliases whose actual target differs from the expected file.
        path = root.joinpath(*parts)
        fd = os.open(path, os.O_RDONLY | os.O_BINARY)
        try:
            expected = str(path)
            if not expected.startswith("\\\\?\\"):
                expected = "\\\\?\\" + expected
            if os.path.normcase(_windows_final_path(fd)) != os.path.normcase(expected):
                raise OSError("File is redirected")
            return fd
        except BaseException:
            os.close(fd)
            raise
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY
    parent = os.open(root.anchor, flags)
    try:
        for part in [*root.parts[1:], *parts[:-1]]:
            child = os.open(part, flags, dir_fd=parent)
            os.close(parent)
            parent = child
        return os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    finally:
        os.close(parent)


def read_local_file(arguments: dict) -> dict[str, str]:
    try:
        config = settings.local_directory_config_file
        if not config:
            raise OSError("Local directory support is disabled")
        root = Path(Path(config).read_text(encoding="utf-8"))
        if not root.is_absolute() or ".." in root.parts or root == Path(root.anchor):
            raise ValueError("Invalid local directory")
        if os.name == "nt" and not re.fullmatch(r"[A-Za-z]:\\", root.anchor):
            raise ValueError("Only local drive paths are supported")
        relative = arguments["path"]
        parts = relative.split("/")
        if any(
            not part or part in {".", ".."} or part.endswith((" ", "."))
            or re.search(r'[\\:\x00-\x1f<>"|?*]', part) or _WINDOWS_DEVICE.match(part)
            for part in parts
        ):
            raise ValueError("Invalid relative path")
        with os.fdopen(_open_file(root, parts), "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_BYTES:
                raise ValueError("Unsupported file")
            data = stream.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES:
                raise ValueError("File is too large")
            return {"path": relative, "text": data.decode("utf-8")}
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise AppError(
            ErrorCode.TOOL_EXECUTION_FAILED,
            "无法读取本地文件。请确认路径在所选目录内，且文件是普通 UTF-8 文本。",
            status_code=422,
        ) from exc

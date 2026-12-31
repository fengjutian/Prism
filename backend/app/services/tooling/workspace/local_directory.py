"""Access regular UTF-8 files through a handle confined to the desktop folder."""

from __future__ import annotations

import ctypes
import json
import logging
import mimetypes
import os
import posixpath
import re
import stat
import zipfile
from collections.abc import Callable
from contextlib import ExitStack, suppress
from ctypes import wintypes
from functools import partial
from hashlib import sha256
from html.parser import HTMLParser
from importlib import import_module
from io import BytesIO
from pathlib import Path
from urllib.parse import unquote, urlparse

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.tenancy import DEFAULT_TENANT, current_tenant
from app.models.entities import ToolDefinition
from app.services.artifacts.service import ArtifactStore, CollectedArtifact, artifact_root
from app.services.governance import data_egress
from app.services.knowledge_base import ocr, parsing
from app.services.knowledge_base.ocr import OcrUnavailable
from app.services.knowledge_base.parsing import NeedsOcrError
from app.services.tooling.core.output_schemas import output_schema_for
from app.services.tooling.workspace import actions as workspace_actions
from app.services.tooling.workspace.move_policy import MOVE_PURPOSE, move_error
from app.workflows import http_node
from app.workflows.http_node import HttpPolicyError

_load_msvcrt = partial(import_module, "msvcrt")
_load_windows_relative_create = partial(import_module, "app.services.tooling.workspace.windows_relative_create")

logger = logging.getLogger(__name__)

# 视觉通道能吃的图片：登记成产物后由运行时回灌给模型，不在这里做格式转换。
_IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff"})

TOOL_NAME = "local_directory.read"
WRITE_TOOL_NAME = "local_directory.modify"
CREATE_TOOL_NAME = "local_directory.create"
EDIT_TOOL_NAME = "local_directory.edit"
MKDIR_TOOL_NAME = "local_directory.mkdir"
DOWNLOAD_TOOL_NAME = "local_directory.download"
STAT_TOOL_NAME = "local_directory.stat"
DOCUMENT_TOOL_NAME = "local_directory.read_document"
CHECK_LINKS_TOOL_NAME = "workspace.check_links"
EXPORT_ZIP_TOOL_NAME = "workspace.export_zip"
MOVE_TOOL_NAME = "local_directory.move"
LOCAL_DIRECTORY_WRITE_TOOLS = frozenset(
    {
        WRITE_TOOL_NAME,
        CREATE_TOOL_NAME,
        EDIT_TOOL_NAME,
        MKDIR_TOOL_NAME,
        DOWNLOAD_TOOL_NAME,
        EXPORT_ZIP_TOOL_NAME,
        MOVE_TOOL_NAME,
    }
)
LOCAL_DIRECTORY_TOOLS = (
    LOCAL_DIRECTORY_WRITE_TOOLS
    | workspace_actions.DIRECTORY_ACTIONS
    | {
        TOOL_NAME,
        STAT_TOOL_NAME,
        DOCUMENT_TOOL_NAME,
        CHECK_LINKS_TOOL_NAME,
    }
)
MAX_BYTES = 128 * 1024
# 文档抽取读的是**原始字节**，比纯文本大得多：PDF / docx 动辄几 MB。
MAX_DOCUMENT_BYTES = 16 * 1024 * 1024
# 抽出来的文本进模型上下文前先切一刀，与旁路阈值同一个量级。
MAX_DOCUMENT_CHARS = 12000
_WINDOWS_DEVICE = re.compile(r"(?i)^(?:con|conin\$|conout\$|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³])(?:\.|$)")


def _directory_entries() -> dict[str, str]:
    if not settings.local_directory_config_file:
        raise OSError("Local directory support is disabled")
    text = Path(settings.local_directory_config_file).read_text(encoding="utf-8").strip()
    if not text:
        return {}
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return {"__legacy__": text}
    if not isinstance(payload, dict):
        raise ValueError("Invalid local directory configuration")
    return {str(key): value for key, value in payload.items() if isinstance(value, str) and value}


def _directory_snapshot(*, agent_id: str | None = None, grant_key: str | None = None) -> tuple[Path, str]:
    entries = _directory_entries()
    if agent_id is not None:
        selected = entries.get(agent_id)
        if selected is None and "__legacy__" in entries:
            selected = entries["__legacy__"]
            agent_id = "__legacy__"
    elif grant_key is not None:
        selected = None
        for entry_id, entry_path in entries.items():
            try:
                candidate = _snapshot(entry_id, entry_path)
            except (OSError, ValueError):
                # A missing folder for another agent cannot validate this grant.
                continue
            if candidate[1] == grant_key:
                return candidate
        raise ValueError("Directory authorization has changed")
    elif entries:
        selected = next(iter(entries.values()))
        agent_id = next(iter(entries))
    else:
        selected = entries.get("__legacy__")
        agent_id = "__legacy__"
    if not selected:
        raise OSError("Local directory is not configured for this agent")
    return _snapshot(agent_id or "__legacy__", selected)


def _snapshot(agent_id: str, selected: str) -> tuple[Path, str]:
    root = Path(selected)
    if not root.is_absolute() or ".." in root.parts or root == Path(root.anchor):
        raise ValueError("Invalid local directory")
    if os.name == "nt" and not re.fullmatch(r"[A-Za-z]:\\", root.anchor):
        raise ValueError("Only local drive paths are supported")
    identity = root.stat()
    if not stat.S_ISDIR(identity.st_mode):
        raise ValueError("Invalid local directory")
    data = (agent_id, str(root), identity.st_dev, identity.st_ino)
    return root, sha256(repr(data).encode("utf-8")).hexdigest()


def local_directory_grant_key(agent_id: str | None = None) -> str | None:
    try:
        return _directory_snapshot(agent_id=agent_id)[1]
    except (OSError, ValueError):
        return None


def authorized_local_directory(grant_key: str | None) -> Path:
    """返回当前生效的授权目录，并校验 Agent 持有的授权快照仍然一致。

    给「需要自己的路径解析、但同样受目录隔离约束」的工具用（目前是 git.*）：
    它们不走 `_open_file`，所以由调用方拿这个根做包含性校验。
    """
    try:
        root, current_key = _directory_snapshot(grant_key=grant_key)
    except (OSError, ValueError) as exc:
        raise AppError(ErrorCode.POLICY_DENIED, "本地目录授权无效", status_code=403) from exc
    if not grant_key or grant_key != current_key:
        raise AppError(ErrorCode.POLICY_DENIED, "本地目录授权无效或已变更", status_code=403)
    return root


def ensure_local_directory_tool(db: Session) -> None:
    if not settings.local_directory_config_file or current_tenant() != DEFAULT_TENANT:
        return
    workspace_actions.register(db, workspace_actions.DIRECTORY_ACTIONS)
    move = (
        db.scalar(select(ToolDefinition).where(ToolDefinition.name == MOVE_TOOL_NAME)) if os.name == "nt" else None
    )
    if move is not None and move.execution_type == "builtin":
        schema = move.input_schema or {}
        properties = schema.get("properties", {})
        if "purpose" not in properties:
            move.input_schema = {**schema, "properties": {**properties, "purpose": MOVE_PURPOSE}}
    if os.name == "nt" and move is None:
        db.add(
            ToolDefinition(
                name=MOVE_TOOL_NAME,
                description="Move a regular file within the authorized workspace without overwriting.",
                execution_type="builtin",
                read_only=False,
                input_schema={
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "minLength": 1, "maxLength": 1024},
                        "destination": {"type": "string", "minLength": 1, "maxLength": 1024},
                        "purpose": MOVE_PURPOSE,
                    },
                    "required": ["path", "destination"],
                    "additionalProperties": False,
                },
            )
        )
    if not db.scalar(select(ToolDefinition.id).where(ToolDefinition.name == EXPORT_ZIP_TOOL_NAME)):
        db.add(
            ToolDefinition(
                name=EXPORT_ZIP_TOOL_NAME,
                description="Package selected workspace files into a new ZIP file, preserving relative paths.",
                execution_type="builtin",
                read_only=False,
                input_schema={
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "maxLength": 1024},
                        "files": {
                            "type": "array",
                            "minItems": 1,
                            "maxItems": 200,
                            "items": {"type": "string", "maxLength": 1024},
                        },
                    },
                    "required": ["path", "files"],
                    "additionalProperties": False,
                },
            )
        )
    if not db.scalar(select(ToolDefinition.id).where(ToolDefinition.name == MKDIR_TOOL_NAME)):
        db.add(
            ToolDefinition(
                name=MKDIR_TOOL_NAME,
                description=(
                    "Create a directory inside the authorized local directory, "
                    "creating missing parent directories as needed."
                ),
                execution_type="builtin",
                input_schema={
                    "type": "object",
                    "properties": {"path": {"type": "string", "minLength": 1, "maxLength": 1024}},
                    "required": ["path"],
                    "additionalProperties": False,
                },
            )
        )
    if settings.web_fetch_enabled and not db.scalar(
        select(ToolDefinition.id).where(ToolDefinition.name == DOWNLOAD_TOOL_NAME)
    ):
        db.add(
            ToolDefinition(
                name=DOWNLOAD_TOOL_NAME,
                description="Download a public HTTP(S) resource to a new file in an existing authorized folder.",
                execution_type="builtin",
                read_only=False,
                input_schema={
                    "type": "object",
                    "properties": {
                        "url": {"type": "string", "minLength": 1, "maxLength": 4096},
                        "path": {"type": "string", "minLength": 1, "maxLength": 1024},
                    },
                    "required": ["url", "path"],
                    "additionalProperties": False,
                },
            )
        )
    for name, description, read_only in (
        (TOOL_NAME, "Read a UTF-8 text file from the authorized local directory.", True),
        (
            STAT_TOOL_NAME,
            "Read a regular file's size and modification time in the authorized local directory.",
            True,
        ),
        (CHECK_LINKS_TOOL_NAME, "Check local resource references in one HTML or CSS file.", True),
        (
            WRITE_TOOL_NAME,
            "Replace the contents of an existing UTF-8 text file in the authorized local directory.",
            False,
        ),
        (
            CREATE_TOOL_NAME,
            "Create a new UTF-8 text file inside the authorized local directory, "
            "creating missing parent directories as needed.",
            False,
        ),
    ):
        if db.scalar(select(ToolDefinition.id).where(ToolDefinition.name == name)):
            continue
        properties = {"path": {"type": "string", "minLength": 1, "maxLength": 1024}}
        if not read_only:
            properties["text"] = {"type": "string", "maxLength": MAX_BYTES}
        db.add(
            ToolDefinition(
                name=name,
                description=description + " Use a relative path.",
                input_schema={
                    "type": "object",
                    "properties": properties,
                    "required": list(properties),
                    "additionalProperties": False,
                },
                output_schema=output_schema_for(name),
                execution_type="builtin",
                enabled=True,
                read_only=read_only,
                timeout_seconds=10.0,
            )
        )
    if not db.scalar(select(ToolDefinition.id).where(ToolDefinition.name == EDIT_TOOL_NAME)):
        db.add(
            ToolDefinition(
                name=EDIT_TOOL_NAME,
                description=(
                    "Replace one unique text snippet in an existing UTF-8 file, or every "
                    "occurrence with all=true. Prefer this over rewriting the whole file. "
                    "Use a relative path."
                ),
                execution_type="builtin",
                enabled=True,
                read_only=False,
                timeout_seconds=10.0,
                input_schema={
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "minLength": 1, "maxLength": 1024},
                        "old": {"type": "string", "minLength": 1, "maxLength": MAX_BYTES},
                        "new": {"type": "string", "maxLength": MAX_BYTES},
                        "all": {"type": "boolean", "default": False},
                    },
                    "required": ["path", "old", "new"],
                    "additionalProperties": False,
                },
            )
        )
    if not db.scalar(select(ToolDefinition.id).where(ToolDefinition.name == DOCUMENT_TOOL_NAME)):
        db.add(
            ToolDefinition(
                name=DOCUMENT_TOOL_NAME,
                description=(
                    "Read one file from the authorized directory into the conversation. "
                    "PDF / Word / Excel / HTML are converted to plain text (max 12000 chars per call, "
                    "use offset to read further). Images are attached to your next turn so you can see "
                    "them, with OCR text as a fallback. Use a relative path."
                ),
                execution_type="builtin",
                enabled=True,
                read_only=True,
                timeout_seconds=30.0,
                input_schema={
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "minLength": 1, "maxLength": 1024},
                        "offset": {"type": "integer", "minimum": 0},
                        "limit": {"type": "integer", "minimum": 1, "maximum": MAX_DOCUMENT_CHARS},
                    },
                    "required": ["path"],
                    "additionalProperties": False,
                },
            )
        )
    db.flush()


def _windows_final_path(fd: int) -> str:
    msvcrt = _load_msvcrt()
    # WinDLL / get_osfhandle 只在 Windows 存在；CI 在 linux 上跑 mypy，
    # typeshed 里没有这两个符号，所以就地收窄一次。
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    get_path = kernel.GetFinalPathNameByHandleW
    get_path.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD]
    get_path.restype = wintypes.DWORD
    buf = ctypes.create_unicode_buffer(32768)
    size = get_path(msvcrt.get_osfhandle(fd), buf, len(buf), 0)  # type: ignore[attr-defined]
    if not 0 < size < len(buf):
        raise OSError("Cannot resolve file handle")
    return buf.value


def _open_parent(root: Path, parts: list[str], *, create: bool = False) -> int:
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY
    parent = os.open(root.anchor, flags)
    try:
        for part in [*root.parts[1:], *parts[:-1]]:
            try:
                child = os.open(part, flags, dir_fd=parent)
            except FileNotFoundError:
                if not create:
                    raise
                with suppress(FileExistsError):
                    os.mkdir(part, 0o700, dir_fd=parent)
                child = os.open(part, flags, dir_fd=parent)
            os.close(parent)
            parent = child
        return parent
    except BaseException:
        os.close(parent)
        raise


def _open_file(root: Path, parts: list[str], *, write: bool, create: bool) -> int:
    access = os.O_RDWR if write else os.O_RDONLY
    if os.name == "nt":
        if create:
            windows = _load_windows_relative_create()
            windows.create_relative_directories(root, parts[:-1])
            return windows.create_relative_file(root.joinpath(*parts[:-1]), parts[-1])
        # Read only after the OS resolves the opened handle. Reject junctions,
        # symlinks, and aliases whose actual target differs from the expected file.
        path = root.joinpath(*parts)
        fd = os.open(path, access | os.O_BINARY)  # type: ignore[attr-defined]  # O_BINARY 仅 Windows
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
    parent = _open_parent(root, parts, create=create)
    try:
        if create:
            access = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        return os.open(parts[-1], access | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=parent)
    finally:
        os.close(parent)


def _file_parts(relative: str) -> list[str]:
    parts = relative.split("/")
    if any(
        not part
        or len(part.encode("utf-16-le")) > 510
        or part in {".", ".."}
        or part.endswith((" ", "."))
        or re.search(r'[\\:\x00-\x1f<>"|?*]', part)
        or _WINDOWS_DEVICE.match(part)
        for part in parts
    ):
        raise ValueError("Invalid relative path")
    return parts


def _access_local_file(
    arguments: dict,
    *,
    write: bool,
    create: bool = False,
    grant_key: str | None = None,
    before_write: Callable[[str | None, str], None] | None = None,
    expected_text: str | None = None,
) -> dict:
    try:
        root, current_key = _directory_snapshot(grant_key=grant_key)
        if grant_key is not None and grant_key != current_key:
            raise ValueError("Directory authorization has changed")
        relative = arguments["path"]
        parts = _file_parts(relative)
        data_to_write = arguments["text"].encode("utf-8") if write else None
        if data_to_write is not None and len(data_to_write) > MAX_BYTES:
            raise ValueError("File is too large")
        fd = _open_file(root, parts, write=write, create=create)
        if create:
            assert data_to_write is not None
            with os.fdopen(fd, "wb") as stream:
                if before_write is not None:
                    before_write(None, arguments["text"])
                return {"path": relative, "bytes_written": stream.write(data_to_write)}
        with os.fdopen(fd, "r+b" if write else "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_BYTES:
                raise ValueError("Unsupported file")
            data = stream.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES:
                raise ValueError("File is too large")
            text = data.decode("utf-8")
            if data_to_write is None:
                return {"path": relative, "text": text}
            if before_write is not None:
                before_write(text, arguments["text"])
            if expected_text is not None and text != expected_text:
                raise AppError(ErrorCode.VALIDATION_ERROR, "File changed since checkpoint", status_code=409)
            stream.seek(0)
            stream.write(data_to_write)
            stream.truncate()
            return {"path": relative, "bytes_written": len(data_to_write)}
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        # These failures happen before any bytes are written: a definitive
        # failure can release its receipt so a corrected path or file can retry.
        definitive = isinstance(
            exc,
            ValueError | FileNotFoundError | FileExistsError | NotADirectoryError | IsADirectoryError,
        )
        raise AppError(
            ErrorCode.VALIDATION_ERROR if definitive else ErrorCode.TOOL_EXECUTION_FAILED,
            "无法访问本地文件。请确认路径在所选目录内，且文件是普通 UTF-8 文本。",
            status_code=422,
        ) from exc


class _ResourceLinks(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.references: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.references.extend(value for name, value in attrs if name in {"href", "src", "poster"} and value)


def check_workspace_links(arguments: dict, *, grant_key: str) -> dict:
    source = arguments["path"]
    text = read_local_file(arguments, grant_key=grant_key)["text"]
    parser = _ResourceLinks()
    if source.lower().endswith((".html", ".htm")):
        parser.feed(text)
    elif not source.lower().endswith(".css"):
        raise AppError(ErrorCode.VALIDATION_ERROR, "请选择 HTML 或 CSS 文件", status_code=422)
    references = parser.references + re.findall(r"""url\(\s*['"]?([^'")]+)['"]?\s*\)""", text, re.I)
    missing = []
    checked = 0
    unique = list(dict.fromkeys(references))
    for reference in unique[:500]:
        try:
            link = urlparse(reference.strip())
        except ValueError:
            continue
        if link.scheme or link.netloc or not link.path:
            continue
        path = unquote(link.path)
        if path.endswith("/") or path == ".":
            path = posixpath.join(path, "index.html")
        target = posixpath.normpath(
            path.lstrip("/") if path.startswith("/") else posixpath.join(posixpath.dirname(source), path)
        )
        checked += 1
        try:
            stat_local_file({"path": target}, grant_key=grant_key)
        except AppError:
            missing.append({"reference": reference, "target": target})
    return {"path": source, "checked": checked, "missing_or_unreadable": missing, "truncated": len(unique) > 500}


def move_requires_approval(arguments: dict, *, grant_key: str | None) -> bool:
    """Protect published paths and format changes. Execution still verifies handles."""
    if error := move_error(arguments):
        raise error
    root = authorized_local_directory(grant_key)
    try:
        source = root.joinpath(*_file_parts(arguments["path"]))
        target = root.joinpath(*_file_parts(arguments["destination"]))
        published = artifact_root() / current_tenant()
        for path in (source, target):
            resolved = path.resolve()
            if not resolved.is_relative_to(root):
                raise ValueError("Outside grant")
            if resolved.is_relative_to(published):
                return True
        return source.suffix.casefold() != target.suffix.casefold()
    except (OSError, ValueError, RuntimeError) as exc:
        raise AppError(ErrorCode.POLICY_DENIED, "工具调用超出任务授权范围", status_code=403) from exc


def move_local_file(arguments: dict, *, grant_key: str) -> dict:
    if error := move_error(arguments):
        raise error
    if os.name != "nt":
        raise AppError(ErrorCode.TOOL_EXECUTION_FAILED, "此工具当前仅支持 Windows", status_code=422)
    verified_directory = _load_windows_relative_create().verified_directory

    source = arguments["path"]
    destination = arguments["destination"]
    try:
        root, current_key = _directory_snapshot(grant_key=grant_key)
        if current_key != grant_key:
            raise ValueError("Directory authorization has changed")
        source_path = root.joinpath(*_file_parts(source))
        destination_path = root.joinpath(*_file_parts(destination))
        parents = dict.fromkeys(
            parent
            for path in (source_path, destination_path)
            for parent in reversed(path.parents)
            if parent != Path(parent.anchor)
        )
        with ExitStack() as handles:
            for parent in parents:
                handles.enter_context(verified_directory(parent))
            if _directory_snapshot(grant_key=grant_key) != (root, grant_key):
                raise ValueError("Directory authorization has changed")
            info = source_path.lstat()
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_nlink != 1
                or (
                    info.st_file_attributes  # type: ignore[attr-defined]  # 仅 Windows
                    & stat.FILE_ATTRIBUTE_REPARSE_POINT  # type: ignore[attr-defined]
                )
            ):
                raise ValueError("Unsupported source file")
            os.rename(source_path, destination_path)
        return {"path": source, "destination": destination}
    except (OSError, ValueError) as exc:
        raise AppError(
            ErrorCode.TOOL_EXECUTION_FAILED, "无法移动文件，请检查源文件、目标目录及同名文件", status_code=422
        ) from exc


def export_workspace_zip(arguments: dict, *, grant_key: str) -> dict:
    limit = 32 * 1024 * 1024
    try:
        root, current_key = _directory_snapshot(grant_key=grant_key)
        if current_key != grant_key:
            raise ValueError("Directory authorization has changed")
        output = arguments["path"]
        output_parts = _file_parts(output)
        files = list(dict.fromkeys(arguments["files"]))
        if not output.lower().endswith(".zip") or not 1 <= len(files) <= 200:
            raise ValueError("Expected a ZIP path and 1 to 200 source files")
        buffer = BytesIO()
        total = 0
        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for path in files:
                fd = _open_file(root, _file_parts(path), write=False, create=False)
                with os.fdopen(fd, "rb") as stream:
                    info = os.fstat(stream.fileno())
                    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                        raise ValueError("Unsupported source file")
                    content = stream.read(limit - total + 1)
                total += len(content)
                if total > limit:
                    raise ValueError("ZIP input exceeds 32 MiB")
                archive.writestr(path, content)
        if _directory_snapshot(grant_key=grant_key) != (root, grant_key):
            raise ValueError("Directory authorization has changed")
        with os.fdopen(_open_file(root, output_parts, write=True, create=True), "wb") as stream:
            size = stream.write(buffer.getbuffer())
        return {"path": output, "files": len(files), "bytes_written": size}
    except (OSError, ValueError) as exc:
        raise AppError(
            ErrorCode.TOOL_EXECUTION_FAILED, "无法导出 ZIP，请检查文件、大小和目标路径", status_code=422
        ) from exc


def stat_local_file(arguments: dict, *, grant_key: str) -> dict:
    try:
        root, current_key = _directory_snapshot(grant_key=grant_key)
        if current_key != grant_key:
            raise ValueError("Directory authorization has changed")
        relative = arguments["path"]
        fd = _open_file(root, _file_parts(relative), write=False, create=False)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError("Unsupported file")
            return {"path": relative, "type": "file", "size_bytes": info.st_size, "modified_at": info.st_mtime}
        finally:
            os.close(fd)
    except (OSError, ValueError) as exc:
        raise AppError(ErrorCode.TOOL_EXECUTION_FAILED, "无法读取文件属性", status_code=422) from exc


def read_local_file(arguments: dict, *, grant_key: str | None = None) -> dict:
    return _access_local_file(arguments, write=False, grant_key=grant_key)


def read_local_document(
    arguments: dict,
    *,
    grant_key: str,
    db: Session | None = None,
    run_id: str | None = None,
    invocation_id: str | None = None,
) -> dict:
    """把授权目录里的一个文件读进对话：文档抽文本，图片走视觉 + OCR。

    为什么单独一个工具：`local_directory.read` 只认 UTF-8 文本且上限 128 KB，
    用户给的 docx / pdf / 截图一律打不开——模型于是只能让用户「把内容贴过来」。

    **图片**不能只抽文本（没有文本层）。这里做两件事：
    1. 把图片登记成产物（`tool_artifacts`），运行时会在下一轮把它作为图片
       回灌给视觉模型——与 `browser.screenshot` 等工具产物同一条通道；
    2. 再用 OCR 引擎抽一遍文字，模型读不了图时至少还有字。
    OCR 不可用不算失败：图片已经登记，视觉通道仍然能用。

    安全边界与该模块其余工具一致：只接受相对路径，经 `_open_file` 拿 handle
    （Windows 上校验最终路径、拒绝 junction / 符号链接），只读不写。
    """
    path, relative, data = _read_local_bytes(arguments, grant_key=grant_key)
    suffix = _suffix_of(relative)

    if suffix in _IMAGE_SUFFIXES:
        return _image_document(
            path=path,
            relative=relative,
            data=data,
            db=db,
            run_id=run_id,
            invocation_id=invocation_id,
        )

    # 延迟导入：解析依赖 pypdf / python-docx / openpyxl，模块加载时不需要它们。
    try:
        text = parsing.extract_text(relative, data)
    except NeedsOcrError:
        # 图片在上面的分支已经处理；这里只可能是「命名成文档、实际是图」的怪文件。
        text = ""
    except AppError as exc:
        if suffix != ".pdf" or "没有可用文本" not in exc.message:
            raise
        # 扫描件 PDF：没有文本层，退回 OCR
        text = _ocr_text(relative, data)[0]
        if not text:
            raise

    offset = max(0, int(arguments.get("offset") or 0))
    limit = arguments.get("limit")
    cap = MAX_DOCUMENT_CHARS
    if limit is not None:
        cap = max(1, min(int(limit), MAX_DOCUMENT_CHARS))
    chunk = text[offset : offset + cap]
    return {
        "path": relative,
        "kind": "text",
        "chars": len(text),
        "offset": offset,
        "text": chunk,
        "eof": offset + len(chunk) >= len(text),
        "hint": (
            "已抽成纯文本。eof=false 时用 offset 继续读下一段；回答里引用原文时不要改写成大意。"
            if offset + len(chunk) < len(text)
            else "已抽成纯文本。"
        ),
    }


def _suffix_of(relative: str) -> str:
    return ("." + relative.rsplit(".", 1)[-1].lower()) if "." in relative else ""


def _read_local_bytes(arguments: dict, *, grant_key: str) -> tuple[Path, str, bytes]:
    """按同一套句柄校验把整个文件读进内存；返回 (真实路径, 相对路径, 字节)。"""
    try:
        root, current_key = _directory_snapshot(grant_key=grant_key)
        if current_key != grant_key:
            raise ValueError("Directory authorization has changed")
        relative = arguments["path"]
        parts = _file_parts(relative)
        fd = _open_file(root, parts, write=False, create=False)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError("Unsupported file")
            if info.st_size > MAX_DOCUMENT_BYTES:
                raise AppError(
                    ErrorCode.TOOL_EXECUTION_FAILED, "输入文档超过 16 MiB，请拆分后重试。", status_code=413
                )
            data = stream.read(MAX_DOCUMENT_BYTES + 1)
        if len(data) > MAX_DOCUMENT_BYTES:
            raise AppError(ErrorCode.TOOL_EXECUTION_FAILED, "输入文档超过 16 MiB，请拆分后重试。", status_code=413)
        return root.joinpath(*parts), relative, data
    except FileNotFoundError as exc:
        raise AppError(
            ErrorCode.TOOL_EXECUTION_FAILED, "未找到本地文档，请检查文件名或附件的 artifact_id。", status_code=404
        ) from exc
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise AppError(
            ErrorCode.TOOL_EXECUTION_FAILED,
            "本地文档路径无效或无权读取，请使用授权目录内普通文件的相对路径。",
            status_code=422,
        ) from exc


def read_local_bytes(path: str, *, grant_key: str) -> bytes:
    """把授权目录里的一个普通文件读进内存（给界面预览/下载用）。

    和工具通道走同一套校验：授权快照要匹配、路径只能是相对路径、不跟随链接、
    单文件上限 16 MiB。安全边界只在这里维护一份。
    """
    _, _, data = _read_local_bytes({"path": path}, grant_key=grant_key)
    return data


def _ocr_text(relative: str, data: bytes) -> tuple[str, str]:
    """OCR 兜底：返回 (文字, 不可用原因)。引擎缺失不是错误，只是没有文字。"""
    provider = ocr.get_ocr_provider()
    try:
        pages = provider.ocr(relative, data)
    except OcrUnavailable as exc:
        return "", str(exc)
    except Exception as exc:  # 识别失败（文件损坏 / 引擎报错）不该让整次调用失败
        logger.info("ocr failed", extra={"fields": {"path": relative[:200], "error": str(exc)[:200]}})
        return "", "OCR 识别失败"
    text = "\n\n".join(value for _, value in sorted(pages.items()) if value.strip()).strip()
    return text, "" if text else "OCR 没有识别出文字"


def _image_document(
    *,
    path: Path,
    relative: str,
    data: bytes,
    db: Session | None,
    run_id: str | None,
    invocation_id: str | None,
) -> dict:
    """图片：登记成产物（视觉通道会回灌）+ OCR 文字。"""
    text, ocr_note = _ocr_text(relative, data)
    artifacts: list[dict] = []
    if db is not None and run_id and invocation_id:
        artifacts = _persist_local_image(
            db=db, path=path, relative=relative, data=data, run_id=run_id, invocation_id=invocation_id
        )

    if artifacts:
        hint = "图片已作为产物登记，下一轮会直接进入视觉输入；OCR 文字只是补充，不要用它替代看图。"
        if ocr_note:
            hint += f"（{ocr_note}）"
    else:
        hint = "图片无法登记成产物，当前通道看不到它本身。"
        if text:
            hint += "下面是 OCR 抽出的文字，只能当参考，不要当成完整内容。"
        else:
            hint += f"可以换 OCR 通道重试：{ocr_note}" if ocr_note else ""

    return {
        "path": relative,
        "kind": "image",
        "chars": len(text),
        "offset": 0,
        "text": text,
        "eof": True,
        "artifacts": artifacts,
        "hint": hint,
    }


def _persist_local_image(
    *,
    db: Session,
    path: Path,
    relative: str,
    data: bytes,
    run_id: str,
    invocation_id: str,
) -> list[dict]:
    """把本地图片登记成产物，供运行时在下一轮回灌给视觉模型。"""
    try:
        rows = ArtifactStore(db).persist(
            invocation_id=invocation_id,
            run_id=run_id,
            tool_name=DOCUMENT_TOOL_NAME,
            artifacts=[
                CollectedArtifact(
                    relative_path=relative,
                    source=path,
                    size=len(data),
                    sha256=sha256(data).hexdigest(),
                )
            ],
        )
    except Exception:  # 产物登记失败不该把「读文件」整件事变成失败
        logger.exception("local image artifact persist failed", extra={"fields": {"path": relative[:200]}})
        return []
    return [
        {
            "artifact_id": row.id,
            "path": row.path,
            "media_type": mimetypes.guess_type(row.path)[0] or "application/octet-stream",
            "size_bytes": row.size_bytes,
        }
        for row in rows
    ]


def modify_local_file(
    arguments: dict,
    *,
    grant_key: str | None = None,
    before_write: Callable[[str | None, str], None] | None = None,
    expected_text: str | None = None,
) -> dict:
    return _access_local_file(
        arguments,
        write=True,
        grant_key=grant_key,
        before_write=before_write,
        expected_text=expected_text,
    )


async def download_local_file(arguments: dict, *, grant_key: str) -> dict:
    if not settings.web_fetch_enabled:
        raise AppError(ErrorCode.POLICY_DENIED, "Web fetch is disabled", status_code=403)
    try:
        root, current_key = _directory_snapshot(grant_key=grant_key)
        if current_key != grant_key:
            raise ValueError("Directory authorization has changed")
        relative = arguments["path"]
        parts = _file_parts(relative)
        url = arguments["url"]
        origin = urlparse(url)
        data_egress.check_destination("web", f"{origin.scheme}://{origin.netloc}")
        response = await http_node.fetch_http(
            url=url,
            timeout_seconds=settings.web_search_timeout_seconds,
            max_response_bytes=settings.web_fetch_max_bytes,
            allowed_hosts=settings.web_allowed_hosts,
            binary=True,
        )
        if response["status"] != 200 or response["truncated"]:
            raise ValueError("Resource request failed or exceeded the download limit")
        if _directory_snapshot(grant_key=grant_key) != (root, grant_key):
            raise ValueError("Directory authorization has changed")
        with os.fdopen(_open_file(root, parts, write=True, create=True), "wb") as stream:
            size = stream.write(response["content"])
        return {"path": relative, "bytes_written": size}
    except (HttpPolicyError, ValueError) as exc:
        raise AppError(ErrorCode.TOOL_EXECUTION_FAILED, str(exc), status_code=422) from exc
    except OSError as exc:
        raise AppError(
            ErrorCode.TOOL_EXECUTION_FAILED,
            "无法写入新文件，请检查授权目录、父目录和目标文件名。",
            status_code=422,
        ) from exc


def make_local_directory(arguments: dict, *, grant_key: str | None = None) -> dict:
    try:
        root, current_key = _directory_snapshot(grant_key=grant_key)
        if grant_key is not None and grant_key != current_key:
            raise ValueError("Directory authorization has changed")
        relative = arguments["path"]
        parts = _file_parts(relative)
        if os.name == "nt":
            windows = _load_windows_relative_create()
            windows.create_relative_directories(root, parts[:-1])
            windows.create_relative_file(root.joinpath(*parts[:-1]), parts[-1], create_directory=True)
        else:
            parent = _open_parent(root, parts, create=True)
            try:
                os.mkdir(parts[-1], mode=0o700, dir_fd=parent)
            finally:
                os.close(parent)
        return {"path": relative, "created": True}
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise AppError(
            ErrorCode.TOOL_EXECUTION_FAILED,
            "无法创建目录。请确认路径在授权目录内、父目录已存在且目标尚未存在。",
            status_code=422,
        ) from exc


def create_local_file(
    arguments: dict,
    *,
    grant_key: str | None = None,
    before_write: Callable[[str | None, str], None] | None = None,
) -> dict:
    return _access_local_file(arguments, write=True, create=True, grant_key=grant_key, before_write=before_write)


def edit_local_file(
    arguments: dict,
    *,
    grant_key: str | None = None,
    before_write: Callable[[str | None, str], None] | None = None,
) -> dict:
    """按文本片段替换文件内容（移植自 deepagents 的 ``edit_file``）。

    与 ``modify``（整文件重写）的区别是**要求唯一命中**：模型改三行不该重写整个
    文件，也不该在「这段文字在文件里出现 7 次」时猜一处改。命中 0 处或多处都返回
    409 并说明原因，让模型补上下文再试，而不是静默改错位置。
    """
    relative = str(arguments.get("path") or "")
    old = str(arguments.get("old") or "")
    new = str(arguments.get("new") or "")
    replace_all = bool(arguments.get("all"))
    if not old:
        raise AppError(ErrorCode.VALIDATION_ERROR, "old 不能为空", status_code=422)

    current = read_local_file({"path": relative}, grant_key=grant_key)["text"]
    occurrences = current.count(old)
    if occurrences == 0:
        raise AppError(
            ErrorCode.TOOL_EXECUTION_FAILED,
            "文件里没有找到 old 这段文本。请先读文件确认原文（包括缩进与换行），不要凭记忆改写。",
            status_code=409,
        )
    if occurrences > 1 and not replace_all:
        raise AppError(
            ErrorCode.TOOL_EXECUTION_FAILED,
            f"old 在文件里命中了 {occurrences} 处。请带上更多上下文使其唯一，或显式传 all=true 全部替换。",
            status_code=409,
            details={"occurrences": occurrences},
        )

    updated = current.replace(old, new, -1 if replace_all else 1)
    written = modify_local_file(
        {"path": relative, "text": updated},
        grant_key=grant_key,
        before_write=before_write,
        expected_text=current,
    )
    return {
        "path": relative,
        "replacements": occurrences if replace_all else 1,
        "bytes_written": written["bytes_written"],
        "hint": "改动已落盘并留了回滚检查点；再读一次文件确认结果。",
    }


def remove_checkpoint_file(path: str, *, grant_key: str, expected_text: str) -> None:
    """Remove a checkpoint-created file only if its contents still match."""
    root, current_key = _directory_snapshot(grant_key=grant_key)
    if grant_key != current_key:
        raise OSError("Directory authorization has changed")
    parts = _file_parts(path)

    def verify(stream):
        info = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1
            or stream.read(MAX_BYTES + 1) != expected_text.encode("utf-8")
        ):
            raise OSError("File changed since checkpoint")
        return info

    if os.name == "nt":
        delete_verified_file = _load_windows_relative_create().delete_verified_file

        delete_verified_file(root.joinpath(*parts), verify)
        return
    parent = _open_parent(root, parts)
    try:
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        with os.fdopen(fd, "rb") as stream:
            info = verify(stream)
            current = os.stat(parts[-1], dir_fd=parent, follow_symlinks=False)
            if not os.path.samestat(info, current):
                raise OSError("File changed since checkpoint")
            os.unlink(parts[-1], dir_fd=parent)
    finally:
        os.close(parent)

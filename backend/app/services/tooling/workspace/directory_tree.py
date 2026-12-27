"""授权目录的只读树工具：``ls`` / ``glob`` / ``grep``。

移植自 deepagents 的同名工具（octop-harness 通过 ``BackendWorkspace`` 复用它们）。
原实现挂在虚拟工作区上；我们的根目录是**桌面端用户选中的那个文件夹**，安全边界
沿用 ``local_directory`` 的既有做法：

- 只接受相对路径，``..`` / 盘符 / 设备名由 ``_file_parts`` 拒绝；
- 遍历时**不跟随符号链接与目录联接**（Windows 的 reparse point 同样是链接）；
- 真正读内容时复用 ``read_local_file``（按 fd 打开、校验最终路径），
  避免「列目录一套检查、读文件另一套检查」；
- 三条工具都是只读，策略层只需 ``local_directory_access=read``。

所有上限都是硬上限：超了就置 ``truncated=true`` 并在 hint 里说明，
**不静默截断**——静默截断会让模型以为「只有这些文件」。
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.tenancy import DEFAULT_TENANT, current_tenant
from app.models.entities import ToolDefinition
from app.services.tooling.core.output_schemas import output_schema_for
from app.services.tooling.workspace import code_navigation
from app.services.tooling.workspace.local_directory import (
    _directory_snapshot,
    _file_parts,
    read_local_file,
)

logger = logging.getLogger(__name__)

LIST_TOOL_NAME = "local_directory.list"
GLOB_TOOL_NAME = "local_directory.glob"
GREP_TOOL_NAME = "local_directory.grep"
TREE_TOOL_NAMES = frozenset({LIST_TOOL_NAME, GLOB_TOOL_NAME, GREP_TOOL_NAME, *code_navigation.DESCRIPTIONS})

MAX_ENTRIES = 500
MAX_DEPTH = 4
MAX_PATTERN_CHARS = 256
MAX_REGEX_CHARS = 200
MAX_GLOB_MATCHES = 200
MAX_GREP_MATCHES = 100
MAX_SCAN_FILES = 500
MAX_LINE_CHARS = 300


def _root(grant_key: str | None = None) -> Path:
    try:
        root, _ = _directory_snapshot(grant_key=grant_key)
    except (OSError, ValueError) as exc:
        raise AppError(
            ErrorCode.TOOL_EXECUTION_FAILED,
            "本地目录未配置或已失效：请让用户在桌面上重新选择工作文件夹。",
            status_code=503,
        ) from exc
    return root


def _parts(raw: Any) -> list[str]:
    """把用户给的相对路径拆成安全的分段（``.`` / 空 = 根目录）。"""
    text = str(raw or ".").strip().replace("\\", "/")
    if text in {"", "."}:
        return []
    if text.startswith("/") or (len(text) > 1 and text[1] == ":"):
        raise AppError(ErrorCode.VALIDATION_ERROR, "路径必须是相对路径", status_code=422)
    cleaned = "/".join(part for part in text.split("/") if part not in {"", "."})
    if not cleaned:
        return []
    try:
        return _file_parts(cleaned)
    except ValueError as exc:
        raise AppError(
            ErrorCode.VALIDATION_ERROR, "路径不合法（不允许 ..、盘符或设备名）", status_code=422
        ) from exc


def _int_arg(value: Any, default: int, *, low: int, high: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(number, high))


def _hint(truncated: bool, what: str) -> str:
    return (
        f"结果达到上限（{what}），只显示了一部分；请缩小 path / pattern 范围再查。"
        if truncated
        else "路径都是相对授权目录的；需要正文时用 local_directory.read。"
    )


def list_local_directory(arguments: dict[str, Any], *, grant_key: str | None = None) -> dict[str, Any]:
    """列目录（默认只列一层，最多四层）。"""
    root = _root(grant_key)
    parts = _parts(arguments.get("path"))
    depth = _int_arg(arguments.get("depth"), 1, low=1, high=MAX_DEPTH)
    base = root.joinpath(*parts)
    if base.is_symlink() or not base.is_dir():
        raise AppError(
            ErrorCode.TOOL_EXECUTION_FAILED,
            f"目录不存在：{'/'.join(parts) or '.'}",
            status_code=422,
        )

    entries: list[dict[str, Any]] = []
    queue: list[tuple[Path, int]] = [(base, 1)]
    truncated = False
    while queue and not truncated:
        current, level = queue.pop(0)
        try:
            with os.scandir(current) as children:
                ordered = sorted(children, key=lambda item: item.name.lower())
        except OSError:
            continue
        for child in ordered:
            if child.is_symlink():
                continue
            relative = Path(child.path).relative_to(root).as_posix()
            try:
                info = child.stat(follow_symlinks=False)
            except OSError:
                info = None
            modified = datetime.fromtimestamp(info.st_mtime, tz=UTC).isoformat() if info is not None else None
            if child.is_dir(follow_symlinks=False):
                entries.append({"name": child.name, "path": relative, "type": "dir", "modified_at": modified})
                if level < depth:
                    queue.append((Path(child.path), level + 1))
            elif child.is_file(follow_symlinks=False):
                entries.append(
                    {
                        "name": child.name,
                        "path": relative,
                        "type": "file",
                        "size": info.st_size if info is not None else None,
                        "modified_at": modified,
                    }
                )
            else:
                continue
            if len(entries) >= MAX_ENTRIES:
                truncated = True
                break

    return {
        "path": "/".join(parts) or ".",
        "entries": entries,
        "count": len(entries),
        "truncated": truncated,
        "hint": _hint(truncated, f"{MAX_ENTRIES} 条"),
    }


def glob_local_directory(arguments: dict[str, Any], *, grant_key: str | None = None) -> dict[str, Any]:
    """按通配模式找文件，例如 ``**/*.tsx``。"""
    root = _root(grant_key)
    pattern = str(arguments.get("pattern") or "").strip().replace("\\", "/")
    if not pattern:
        raise AppError(ErrorCode.VALIDATION_ERROR, "pattern 不能为空", status_code=422)
    if len(pattern) > MAX_PATTERN_CHARS:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"pattern 过长（上限 {MAX_PATTERN_CHARS} 字符）",
            status_code=422,
        )
    if pattern.startswith("/") or ".." in pattern.split("/"):
        raise AppError(ErrorCode.VALIDATION_ERROR, "pattern 必须是相对模式，且不能包含 ..", status_code=422)
    limit = _int_arg(arguments.get("limit"), MAX_GLOB_MATCHES, low=1, high=MAX_GLOB_MATCHES)

    matches: list[str] = []
    truncated = False
    try:
        for candidate in root.glob(pattern):
            if candidate.is_symlink() or not candidate.is_file():
                continue
            try:
                matches.append(candidate.relative_to(root).as_posix())
            except ValueError:  # 理论上不会发生：glob 的结果都在 root 下
                continue
            if len(matches) >= limit:
                truncated = True
                break
    except (ValueError, OSError) as exc:
        raise AppError(ErrorCode.VALIDATION_ERROR, f"pattern 无法解析：{exc}", status_code=422) from exc

    return {
        "pattern": pattern,
        "matches": matches,
        "count": len(matches),
        "truncated": truncated,
        "hint": _hint(truncated, f"{limit} 条命中"),
    }


def _walk_files(root: Path, base_parts: list[str], file_glob: str | None) -> Iterator[str]:
    """遍历目录下的普通文件，跳过符号链接；只产出相对路径。"""
    base = root.joinpath(*base_parts)
    if base.is_symlink() or not base.is_dir():
        raise AppError(
            ErrorCode.TOOL_EXECUTION_FAILED,
            f"目录不存在：{'/'.join(base_parts) or '.'}",
            status_code=422,
        )
    for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
        dirnames[:] = [name for name in dirnames if not os.path.islink(os.path.join(dirpath, name))]
        for name in filenames:
            full = Path(dirpath) / name
            if full.is_symlink():
                continue
            if file_glob and not full.match(file_glob):
                continue
            try:
                yield full.relative_to(root).as_posix()
            except ValueError:
                continue


def grep_local_directory(arguments: dict[str, Any], *, grant_key: str | None = None) -> dict[str, Any]:
    """在授权目录里按正则搜索文件内容。"""
    root = _root(grant_key)
    raw = str(arguments.get("pattern") or "")
    if not raw:
        raise AppError(ErrorCode.VALIDATION_ERROR, "pattern 不能为空", status_code=422)
    if len(raw) > MAX_REGEX_CHARS:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"正则过长（上限 {MAX_REGEX_CHARS} 字符）",
            status_code=422,
        )
    flags = 0 if arguments.get("case_sensitive") else re.IGNORECASE
    try:
        regex = re.compile(raw, flags)
    except re.error as exc:
        raise AppError(ErrorCode.VALIDATION_ERROR, f"正则不合法：{exc}", status_code=422) from exc

    parts = _parts(arguments.get("path"))
    file_glob = str(arguments.get("glob") or "").strip() or None
    limit = _int_arg(arguments.get("max_results"), 50, low=1, high=MAX_GREP_MATCHES)

    matches: list[dict[str, Any]] = []
    scanned = 0
    truncated = False
    for relative in _walk_files(root, parts, file_glob):
        if scanned >= MAX_SCAN_FILES:
            truncated = True
            break
        scanned += 1
        try:
            text = read_local_file({"path": relative})["text"]
        except AppError:  # 二进制、超大、非 UTF-8：跳过而不是中断整次搜索
            continue
        if "\x00" in text[:1024]:
            continue
        for line_number, line in enumerate(text.splitlines(), start=1):
            if not regex.search(line):
                continue
            matches.append(
                {
                    "path": relative,
                    "line": line_number,
                    "text": line.strip()[:MAX_LINE_CHARS],
                }
            )
            if len(matches) >= limit:
                truncated = True
                break
        if len(matches) >= limit:
            break

    return {
        "pattern": raw,
        "matches": matches,
        "count": len(matches),
        "scanned_files": scanned,
        "truncated": truncated,
        "hint": _hint(truncated, f"{limit} 条命中 / {MAX_SCAN_FILES} 个文件"),
    }


def ensure_local_directory_tree_tools(db: Session) -> list[str]:
    """注册目录树和代码导航工具，共用本地目录读取权限。"""
    if not settings.local_directory_config_file or current_tenant() != DEFAULT_TENANT:
        return []

    definitions: tuple[tuple[str, str, dict[str, Any], float], ...] = (
        *(
            (name, description, code_navigation.schema(name), 20.0)
            for name, description in code_navigation.DESCRIPTIONS.items()
        ),
        (
            LIST_TOOL_NAME,
            "列出授权目录里的文件与子目录（相对路径、最多 4 层）。开始任务时先看目录结构，不要猜文件名。",
            {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "maxLength": 1024, "description": "相对目录，默认根目录"},
                    "depth": {"type": "integer", "minimum": 1, "maximum": MAX_DEPTH, "default": 1},
                },
                "additionalProperties": False,
            },
            10.0,
        ),
        (
            GLOB_TOOL_NAME,
            "按通配模式查找文件，例如 **/*.tsx、src/**/*.css。只返回相对路径。",
            {
                "type": "object",
                "properties": {
                    "pattern": {"type": "string", "minLength": 1, "maxLength": MAX_PATTERN_CHARS},
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": MAX_GLOB_MATCHES,
                        "default": MAX_GLOB_MATCHES,
                    },
                },
                "required": ["pattern"],
                "additionalProperties": False,
            },
            15.0,
        ),
        (
            GREP_TOOL_NAME,
            "在授权目录里按正则搜索文件内容，返回 路径 / 行号 / 该行文本。适合找「这个颜色/路由/类名出现在哪」。",
            {
                "type": "object",
                "properties": {
                    "pattern": {"type": "string", "minLength": 1, "maxLength": MAX_REGEX_CHARS},
                    "path": {"type": "string", "maxLength": 1024, "description": "相对目录，默认根目录"},
                    "glob": {
                        "type": "string",
                        "maxLength": MAX_PATTERN_CHARS,
                        "description": "只搜匹配的文件名，如 *.ts",
                    },
                    "max_results": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": MAX_GREP_MATCHES,
                        "default": 50,
                    },
                    "case_sensitive": {"type": "boolean", "default": False},
                },
                "required": ["pattern"],
                "additionalProperties": False,
            },
            20.0,
        ),
    )

    registered: list[str] = []
    for name, description, schema, timeout in definitions:
        if db.scalar(select(ToolDefinition.id).where(ToolDefinition.name == name)):
            continue
        db.add(
            ToolDefinition(
                name=name,
                description=description,
                input_schema=schema,
                output_schema=output_schema_for(name),
                execution_type="builtin",
                enabled=True,
                read_only=True,
                timeout_seconds=timeout,
            )
        )
        registered.append(name)
    if registered:
        db.flush()
        logger.info("已注册本地目录树工具", extra={"fields": {"tools": sorted(registered)}})
    return registered

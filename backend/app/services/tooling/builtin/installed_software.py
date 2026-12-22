"""内置工具 ``desktop.installed_software``：只读枚举本机已安装的软件。

「本机」指**运行 Agent Core 的机器**。桌面客户端里就是用户自己的电脑；
服务端部署里是跑后端的宿主机 / 容器。工具只读，不启动、卸载或修改任何软件。

各平台的数据来源都采用**固定位置 / 固定命令**，不接受用户传入路径或命令：

- Windows：注册表卸载项（HKLM 64/32 位与 HKCU）；
- macOS：扫描应用程序目录里的 ``.app`` 包并读取 ``Info.plist``；
- Linux：dpkg 状态文件、rpm、pacman 本地库、flatpak 与 snap 的固定清单命令。

输出按名称排序并分页，避免一次把几百条记录塞进模型上下文。
"""

from __future__ import annotations

import logging
import os
import plistlib
import shutil
import subprocess
import sys
from functools import partial
from importlib import import_module
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import ToolDefinition

_load_winreg = partial(import_module, "winreg")


logger = logging.getLogger(__name__)

INSTALLED_SOFTWARE_TOOL = "desktop.installed_software"

DEFAULT_LIMIT = 100
MAX_LIMIT = 500
MAX_OFFSET = 1_000_000
MAX_QUERY_LENGTH = 200
_MAX_NAME = 200
_MAX_VERSION = 100
_MAX_TEXT = 240
_MAX_LOCATION = 400
# 单条命令的预算。工具整体超时由 ToolDefinition.timeout_seconds 控制。
_COMMAND_TIMEOUT_SECONDS = 8.0

INSTALLED_SOFTWARE_DESCRIPTION = (
    "列出运行 Agent Core 的这台电脑上已安装的软件（Windows 卸载注册表、macOS 应用包、"
    "Linux dpkg/rpm/pacman/flatpak/snap）。只读，不改动任何软件。"
    "适合回答「电脑上装了什么」「有没有装某软件」；返回 name、version、publisher、source 等字段，"
    "默认按名称排序并分页。可用 query 过滤名称 / 版本 / 发行方 / 标识。"
    "注意：服务端部署时这里指后端宿主机，不是调用者自己的设备。"
)

INSTALLED_SOFTWARE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "query": {
            "type": "string",
            "maxLength": MAX_QUERY_LENGTH,
            "description": "可选过滤词，不区分大小写，匹配名称、版本、发行方或标识。",
        },
        "limit": {
            "type": "integer",
            "minimum": 1,
            "maximum": MAX_LIMIT,
            "description": f"返回条数，默认 {DEFAULT_LIMIT}，最大 {MAX_LIMIT}。",
        },
        "offset": {
            "type": "integer",
            "minimum": 0,
            "maximum": MAX_OFFSET,
            "description": "分页偏移，默认 0。",
        },
    },
    "additionalProperties": False,
}

_PLATFORM_HINTS = {
    "windows": "Windows 从注册表卸载项读取；部分系统组件与更新会被过滤。",
    "macos": "macOS 扫描 /Applications、/System/Applications 与 Homebrew Cask 的应用包。",
    "linux": "Linux 读取 dpkg、rpm、pacman、flatpak 与 snap 的已安装包清单。",
    "unknown": "当前平台没有实现已安装软件枚举，工具会返回空列表。",
}

_EMPTY_HINT = (
    "没有发现任何已安装软件记录。若本机确实装过软件，请确认 Agent Core 有权限读取系统包数据库；"
    "该工具不会修改或卸载任何软件。"
)


def _clean(value: Any, max_length: int) -> str:
    text = " ".join(str(value).split()) if value is not None else ""
    return text[:max_length]


def _platform_family(platform_name: str | None = None) -> str:
    name = platform_name or sys.platform
    if name.startswith("win"):
        return "windows"
    if name == "darwin":
        return "macos"
    if name.startswith("linux"):
        return "linux"
    return "unknown"


def _normalize_entry(raw: dict[str, Any]) -> dict[str, Any] | None:
    name = _clean(raw.get("name"), _MAX_NAME)
    if not name:
        return None
    entry: dict[str, Any] = {
        "name": name,
        "version": _clean(raw.get("version"), _MAX_VERSION),
        "source": _clean(raw.get("source"), 40) or "unknown",
    }
    for key, limit in (
        ("publisher", _MAX_TEXT),
        ("identifier", _MAX_TEXT),
        ("install_location", _MAX_LOCATION),
    ):
        value = _clean(raw.get(key), limit)
        if value:
            entry[key] = value
    return entry


def _dedupe(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[tuple[str, str]] = set()
    unique: list[dict[str, Any]] = []
    for entry in entries:
        normalized = _normalize_entry(entry)
        if normalized is None:
            continue
        key = (normalized["name"].casefold(), normalized["version"].casefold())
        if key in seen:
            continue
        seen.add(key)
        unique.append(normalized)
    return unique


def _matches(entry: dict[str, Any], query: str) -> bool:
    needle = query.casefold()
    return any(
        needle in str(entry.get(field, "")).casefold()
        for field in ("name", "version", "publisher", "identifier", "install_location")
    )


def _paginate(
    entries: list[dict[str, Any]], *, query: str, limit: int, offset: int
) -> tuple[list[dict[str, Any]], int]:
    filtered = [entry for entry in entries if not query or _matches(entry, query)]
    filtered.sort(key=lambda entry: (entry["name"].casefold(), entry["version"].casefold()))
    return filtered[offset : offset + limit], len(filtered)


def _int_argument(arguments: dict[str, Any], key: str, *, default: int, minimum: int, maximum: int) -> int:
    value = arguments.get(key)
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{key} 必须是整数")
    if value < minimum or value > maximum:
        raise ValueError(f"{key} 必须在 {minimum} 到 {maximum} 之间")
    return value


def _query_argument(arguments: dict[str, Any]) -> str:
    value = arguments.get("query")
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError("query 必须是字符串")
    return value.strip()[:MAX_QUERY_LENGTH]


# ---------------------------------------------------------------------------
# Windows
# ---------------------------------------------------------------------------


def _flag_is_set(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, int | float):
        return value == 1
    return str(value).strip().lower() in {"1", "true", "yes"}


def _read_uninstall_key(winreg_module: Any, subkey: Any) -> dict[str, Any] | None:
    values: dict[str, Any] = {}
    for name in (
        "DisplayName",
        "DisplayVersion",
        "Publisher",
        "InstallLocation",
        "SystemComponent",
        "ReleaseType",
    ):
        try:
            value, _ = winreg_module.QueryValueEx(subkey, name)
        except OSError:
            continue
        values[name] = value
    name = _clean(values.get("DisplayName"), _MAX_NAME)
    if not name:
        return None
    if _flag_is_set(values.get("SystemComponent")):
        return None
    release_type = _clean(values.get("ReleaseType"), 40).casefold()
    if release_type in {"update", "hotfix"}:
        return None
    return {
        "name": name,
        "version": values.get("DisplayVersion") or "",
        "publisher": values.get("Publisher") or "",
        "install_location": values.get("InstallLocation") or "",
        "source": "windows-registry",
    }


def _windows_entries(winreg_module: Any | None = None) -> list[dict[str, Any]]:
    if winreg_module is None:
        if sys.platform != "win32":
            return []
        winreg_module = _load_winreg()

    entries: list[dict[str, Any]] = []
    uninstall = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
    views = [
        getattr(winreg_module, "KEY_WOW64_64KEY", 0),
        getattr(winreg_module, "KEY_WOW64_32KEY", 0),
    ]
    # 常量缺失时两种视图退化成同一个值，去重避免重复扫描。
    views = list(dict.fromkeys(views))
    locations = [
        (winreg_module.HKEY_LOCAL_MACHINE, uninstall),
        (winreg_module.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg_module.HKEY_CURRENT_USER, uninstall),
    ]
    for root, path in locations:
        for view in views:
            access = winreg_module.KEY_READ | view
            try:
                with winreg_module.OpenKey(root, path, 0, access) as key:
                    index = 0
                    while True:
                        try:
                            subkey_name = winreg_module.EnumKey(key, index)
                        except OSError:
                            break
                        index += 1
                        try:
                            with winreg_module.OpenKey(key, subkey_name) as subkey:
                                entry = _read_uninstall_key(winreg_module, subkey)
                        except OSError:
                            continue
                        if entry is not None:
                            entries.append(entry)
            except OSError:
                continue
    return entries


# ---------------------------------------------------------------------------
# macOS
# ---------------------------------------------------------------------------

_MACOS_APP_ROOTS = (
    Path("/Applications"),
    Path("/System/Applications"),
    Path("/System/Library/CoreServices"),
    Path.home() / "Applications",
    Path("/opt/homebrew/Caskroom"),
    Path("/usr/local/Caskroom"),
)


def _iter_app_bundles(root: Path, *, max_depth: int = 4) -> list[Path]:
    found: list[Path] = []
    root_parts = len(root.parts)
    for current, directories, _files in os.walk(root):
        path = Path(current)
        if path.suffix.casefold() == ".app":
            found.append(path)
            directories[:] = []
            continue
        if len(path.parts) - root_parts >= max_depth:
            directories[:] = []
    return found


def _read_app_bundle(app: Path) -> dict[str, Any] | None:
    plist_path = app / "Contents" / "Info.plist"
    try:
        with plist_path.open("rb") as handle:
            info = plistlib.load(handle)
    except (OSError, plistlib.InvalidFileException, ValueError):
        return None
    if not isinstance(info, dict):
        return None
    name = _clean(info.get("CFBundleDisplayName") or info.get("CFBundleName") or app.stem, _MAX_NAME)
    if not name:
        return None
    return {
        "name": name,
        "version": info.get("CFBundleShortVersionString") or info.get("CFBundleVersion") or "",
        "identifier": info.get("CFBundleIdentifier") or "",
        "install_location": str(app),
        "source": "macos-app-bundle",
    }


def _macos_entries(roots: tuple[Path, ...] | list[Path] | None = None) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for root in roots if roots is not None else _MACOS_APP_ROOTS:
        if not root.is_dir():
            continue
        for app in _iter_app_bundles(root):
            entry = _read_app_bundle(app)
            if entry is not None:
                entries.append(entry)
    return entries


# ---------------------------------------------------------------------------
# Linux
# ---------------------------------------------------------------------------


def _parse_dpkg_status(path: Path) -> list[dict[str, Any]]:
    """解析 ``/var/lib/dpkg/status``，只保留真正处于 installed 状态的包。"""
    try:
        content = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    entries: list[dict[str, Any]] = []
    package: dict[str, str] = {}

    def flush() -> None:
        if not package.get("Package"):
            return
        status = package.get("Status", "")
        if " installed" not in f" {status}":
            return
        entries.append(
            {
                "name": package["Package"],
                "version": package.get("Version", ""),
                "source": "dpkg",
            }
        )

    for line in content.splitlines():
        if not line.strip():
            flush()
            package = {}
            continue
        if line[:1].isspace() or ":" not in line:
            continue
        key, _, value = line.partition(":")
        if key in {"Package", "Version", "Status"}:
            package[key] = value.strip()
    flush()
    return entries


def _run_fixed_command(command: list[str]) -> list[str]:
    executable = shutil.which(command[0])
    if executable is None:
        return []
    try:
        completed = subprocess.run(
            [executable, *command[1:]],
            capture_output=True,
            text=True,
            timeout=_COMMAND_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if completed.returncode != 0:
        return []
    return completed.stdout.splitlines()


def _rpm_entries() -> list[dict[str, Any]]:
    lines = _run_fixed_command(
        ["rpm", "-qa", "--queryformat", "%{NAME}\t%{VERSION}-%{RELEASE}\t%{VENDOR}\n"]
    )
    entries = []
    for line in lines:
        parts = line.split("\t")
        if not parts or not parts[0].strip():
            continue
        name = parts[0]
        version = parts[1] if len(parts) > 1 else ""
        publisher = parts[2] if len(parts) > 2 else ""
        entries.append({"name": name, "version": version, "publisher": publisher, "source": "rpm"})
    return entries


def _parse_pacman_desc(path: Path) -> dict[str, Any] | None:
    try:
        content = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    sections: dict[str, str] = {}
    current: str | None = None
    for line in content.splitlines():
        stripped = line.strip()
        if stripped.startswith("%") and stripped.endswith("%") and len(stripped) > 2:
            current = stripped[1:-1]
            continue
        if current and stripped and current not in sections:
            sections[current] = stripped
    if not sections.get("NAME"):
        return None
    return {
        "name": sections.get("NAME", ""),
        "version": sections.get("VERSION", ""),
        "publisher": sections.get("PACKAGER", ""),
        "source": "pacman",
    }


def _pacman_entries(local_db: Path) -> list[dict[str, Any]]:
    if not local_db.is_dir():
        return []
    entries: list[dict[str, Any]] = []
    try:
        children = sorted(local_db.iterdir(), key=lambda item: item.name)
    except OSError:
        return []
    for child in children:
        if not child.is_dir():
            continue
        entry = _parse_pacman_desc(child / "desc")
        if entry is not None:
            entries.append(entry)
    return entries


def _flatpak_entries() -> list[dict[str, Any]]:
    lines = _run_fixed_command(
        ["flatpak", "list", "--app", "--columns=application,name,version,origin"]
    )
    entries = []
    for line in lines:
        parts = line.split("\t")
        if not parts or not parts[0].strip():
            continue
        identifier = parts[0]
        name = parts[1] if len(parts) > 1 and parts[1].strip() else identifier
        version = parts[2] if len(parts) > 2 else ""
        publisher = parts[3] if len(parts) > 3 else ""
        entries.append(
            {
                "name": name,
                "version": version,
                "publisher": publisher,
                "identifier": identifier,
                "source": "flatpak",
            }
        )
    return entries


def _snap_entries() -> list[dict[str, Any]]:
    lines = _run_fixed_command(["snap", "list"])
    entries = []
    for line in lines[1:]:  # 第一行是表头
        parts = line.split()
        if len(parts) < 2:
            continue
        entries.append({"name": parts[0], "version": parts[1], "source": "snap"})
    return entries


def _linux_entries() -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    entries.extend(_parse_dpkg_status(Path("/var/lib/dpkg/status")))
    entries.extend(_rpm_entries())
    entries.extend(_pacman_entries(Path("/var/lib/pacman/local")))
    entries.extend(_flatpak_entries())
    entries.extend(_snap_entries())
    return entries


# ---------------------------------------------------------------------------
# 汇总与工具入口
# ---------------------------------------------------------------------------


def collect_installed_software(platform_name: str | None = None) -> list[dict[str, Any]]:
    """按平台收集并归一化已安装软件条目（未过滤、未分页）。"""
    family = _platform_family(platform_name)
    if family == "windows":
        raw = _windows_entries()
    elif family == "macos":
        raw = _macos_entries()
    elif family == "linux":
        raw = _linux_entries()
    else:
        raw = []
    return _dedupe(raw)


def run_installed_software(arguments: dict[str, Any]) -> dict[str, Any]:
    """执行 ``desktop.installed_software``。参数错误返回可读错误，不抛异常。"""
    try:
        query = _query_argument(arguments or {})
        limit = _int_argument(
            arguments or {}, "limit", default=DEFAULT_LIMIT, minimum=1, maximum=MAX_LIMIT
        )
        offset = _int_argument(
            arguments or {}, "offset", default=0, minimum=0, maximum=MAX_OFFSET
        )
    except ValueError as exc:
        return {
            "error": str(exc),
            "hint": "query 传字符串；limit 取 1..500；offset 取非负整数。",
        }

    family = _platform_family()
    try:
        all_entries = collect_installed_software()
    except Exception:
        logger.exception("installed software collection failed", extra={"fields": {"platform": family}})
        return {
            "platform": family,
            "items": [],
            "total": 0,
            "returned": 0,
            "offset": offset,
            "has_more": False,
            "error": "读取本机已安装软件失败",
            "hint": "请确认 Agent Core 进程有权限读取当前平台的软件清单；该工具只读，不会修改软件。",
        }

    items, total = _paginate(all_entries, query=query, limit=limit, offset=offset)
    sources = sorted({entry["source"] for entry in all_entries})
    result: dict[str, Any] = {
        "platform": family,
        "sources": sources,
        "total": total,
        "returned": len(items),
        "offset": offset,
        "has_more": offset + len(items) < total,
        "items": items,
    }
    if query:
        result["query"] = query
    if total == 0:
        result["hint"] = _PLATFORM_HINTS.get(family, _EMPTY_HINT) if query else _EMPTY_HINT
    return result


def ensure_installed_software_tool(db: Session) -> list[str]:
    """在当前租户注册 ``desktop.installed_software``；已存在就不动。"""
    if db.scalar(
        select(ToolDefinition.id).where(ToolDefinition.name == INSTALLED_SOFTWARE_TOOL)
    ):
        return []
    db.add(
        ToolDefinition(
            name=INSTALLED_SOFTWARE_TOOL,
            description=INSTALLED_SOFTWARE_DESCRIPTION,
            input_schema=INSTALLED_SOFTWARE_SCHEMA,
            execution_type="builtin",
            enabled=True,
            read_only=True,
            timeout_seconds=30.0,
        )
    )
    db.flush()
    logger.info("已注册内置工具", extra={"fields": {"tools": [INSTALLED_SOFTWARE_TOOL]}})
    return [INSTALLED_SOFTWARE_TOOL]

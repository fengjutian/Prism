"""Explicit, operator-owned grants, separate from agent-editable tool arguments."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import stat
import subprocess
from contextlib import suppress
from pathlib import Path
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.tenancy import DEFAULT_TENANT, current_tenant
from app.models.entities import ToolDefinition
from app.services.tooling.builtin.web import WEB_FETCH_TOOL, run_web_tool
from app.services.tooling.workspace.local_directory import MAX_BYTES, _file_parts, _open_file

EXTERNAL = "filesystem.external"
PRIVATE = "filesystem.private"
NETWORK = "network.access"
TOOLS = {
    EXTERNAL: "在管理员指定的额外项目目录中读取或更新 UTF-8 文件。path 必须为相对路径。提供 text 将覆盖现有文件。",
    PRIVATE: "只读管理员逐个指定的个人文本文件。文件内容将进入会话。",
    "host.exec": "执行管理员预设的宿主机命令。不能传入命令或额外参数。",
    "system.config": "执行管理员预设的系统配置查询或修改操作。",
    "package.install": "执行管理员预设的项目依赖安装操作。",
    "service.manage": "执行管理员预设的开发服务启动、停止、重启或状态查询。",
    NETWORK: "通过平台网络出口读取管理员指定的 HTTPS 资源，不改变其他工具的网络权限。",
}


def denied() -> AppError:
    return AppError(
        ErrorCode.POLICY_DENIED,
        "此工具需要管理员在 PRISM_TOOL_SCOPES 中配置当前 Agent 的操作范围，并逐次审批。请检查授权和操作版本。",
        status_code=403,
    )


def schema(name: str, choices: list[str] | None = None) -> dict:
    fields = {"operation": {"type": "string", "maxLength": 96}}
    if choices is not None:
        fields["operation"]["enum"] = choices
    required = ["operation"]
    if name == EXTERNAL:
        fields["path"] = {"type": "string", "minLength": 1, "maxLength": 1024}
        fields["text"] = {"type": "string", "maxLength": MAX_BYTES}
        required.append("path")
    return {"type": "object", "properties": fields, "required": required, "additionalProperties": False}


def register(db: Session) -> None:
    if current_tenant() != DEFAULT_TENANT:
        return
    existing = set(db.scalars(select(ToolDefinition.name).where(ToolDefinition.name.in_(TOOLS))))
    for name, description in TOOLS.items():
        if name not in existing:
            db.add(
                ToolDefinition(
                    name=name,
                    description=description + " 每次调用均需审批。",
                    input_schema=schema(name),
                    execution_type="builtin",
                    enabled=True,
                    requires_approval=True,
                    read_only=False,
                    timeout_seconds=120,
                )
            )
    db.flush()


def _absolute(value: object) -> bool:
    if not isinstance(value, str) or not value or "\0" in value:
        return False
    path = Path(value)
    return (
        path.is_absolute()
        and bool(path.name)
        and ".." not in path.parts
        and (os.name != "nt" or bool(re.fullmatch(r"[A-Za-z]:\\", path.anchor)))
    )


def _valid(name: str, spec: dict) -> bool:
    if name == EXTERNAL:
        return set(spec) == {"root", "access"} and _absolute(spec["root"]) and spec["access"] in ("read", "edit")
    if name == PRIVATE:
        return set(spec) == {"file"} and _absolute(spec["file"])
    if name == NETWORK:
        if not settings.web_fetch_enabled or set(spec) != {"url"} or not isinstance(spec["url"], str):
            return False
        url = urlsplit(spec["url"])
        return url.scheme == "https" and bool(url.hostname) and url.username is None and not url.fragment
    argv = spec.get("argv")
    return bool(
        set(spec) == {"argv", "cwd"}
        and _absolute(spec["cwd"])
        and isinstance(argv, list)
        and argv
        and _absolute(argv[0])
        and all(isinstance(s, str) and "\0" not in s for s in argv)
        and Path(argv[0]).suffix.lower() not in (".cmd", ".bat")
    )


def operations(agent_id: str | None, name: str) -> dict[str, dict]:
    if not agent_id or current_tenant() != DEFAULT_TENANT or name not in TOOLS:
        return {}
    try:
        grants = json.loads(os.getenv("PRISM_TOOL_SCOPES", "{}")).get(agent_id, {}).get(name, {})
        result = {}
        for label, spec in grants.items():
            if not re.fullmatch(r"[\w.-]{1,60}", label) or not isinstance(spec, dict) or not _valid(name, spec):
                return {}
            # An old approval cannot authorize a different target under a reused label.
            identity = json.dumps([agent_id, name, spec], sort_keys=True).encode()
            result[f"{label}@{hashlib.sha256(identity).hexdigest()[:24]}"] = spec
        return result
    except (ValueError, TypeError, AttributeError, RecursionError):
        return {}


def resolve(agent_id: str | None, name: str, args: dict) -> dict:
    operation = args.get("operation")
    spec = operations(agent_id, name).get(operation) if isinstance(operation, str) else None
    if not spec or set(args) - schema(name)["properties"].keys():
        raise denied()
    if name == EXTERNAL:
        if "text" in args and spec["access"] != "edit":
            raise denied()
        try:
            _file_parts(args["path"])
        except (ValueError, AttributeError, KeyError) as exc:
            raise denied() from exc
    return spec


def _file(spec: dict, args: dict) -> dict:
    if "file" in spec:
        path = Path(spec["file"])
        root, relative = path.parent, path.name
    else:
        root, relative = Path(spec["root"]), args["path"]
    parts = _file_parts(relative)
    data = args["text"].encode() if "text" in args else None
    if data is not None and len(data) > MAX_BYTES:
        raise denied()
    if root.resolve(strict=True) != root:
        raise denied()
    current = root
    for part in parts:
        current /= part
        info = current.lstat()
        if (
            stat.S_ISLNK(info.st_mode)
            or getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
            or current.is_mount()
        ):
            raise denied()
    if not stat.S_ISREG(info.st_mode):
        raise denied()
    fd = _open_file(root, parts, write=data is not None, create=False)
    with os.fdopen(fd, "r+b" if data is not None else "rb") as stream:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_BYTES:
            raise denied()
        raw = stream.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES or b"\0" in raw:
            raise denied()
        text = raw.decode()
        if data is None:
            return {"text": text}
        stream.seek(0)
        stream.write(data)
        stream.truncate()
        return {"bytes_written": len(data)}


async def _command(spec: dict) -> dict:
    # No shell, interpolation, inherited credentials or model-controlled argv/cwd.
    cwd = Path(spec["cwd"])
    executable = Path(spec["argv"][0])
    if cwd.resolve(strict=True) != cwd or executable.resolve(strict=True) != executable:
        raise denied()
    env = {key: os.environ[key] for key in ("SystemRoot", "WINDIR", "TEMP", "TMP", "LANG") if key in os.environ}
    # Windows' default search path includes the current directory.
    system_path = str(Path(env["SystemRoot"]) / "System32") if os.name == "nt" else os.defpath
    env["PATH"] = os.pathsep.join([str(executable.parent), system_path])
    proc = await asyncio.create_subprocess_exec(
        *spec["argv"],
        cwd=cwd,
        env=env,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
    )
    stdout = proc.stdout
    assert stdout is not None
    output = bytearray()
    try:
        async with asyncio.timeout(110):
            while chunk := await stdout.read(8192):
                output.extend(chunk)
                if len(output) > 65536:
                    raise denied()
            code = await proc.wait()
    finally:
        if proc.returncode is None:
            with suppress(ProcessLookupError):
                proc.kill()
            # Never wait indefinitely on pipes held open by a child of the preset.
            await asyncio.wait_for(proc.wait(), timeout=2)
    if code:
        raise AppError(ErrorCode.TOOL_EXECUTION_FAILED, f"预设操作执行失败，退出码 {code}", status_code=502)
    return {"exit_code": code, "output": output.decode(errors="replace")}


async def execute(agent_id: str | None, name: str, args: dict) -> dict:
    spec = resolve(agent_id, name, args)
    try:
        if name in (EXTERNAL, PRIVATE):
            return await asyncio.to_thread(_file, spec, args)
        if name == NETWORK:
            return await run_web_tool(WEB_FETCH_TOOL, {"url": spec["url"]})
        return await _command(spec)
    except (OSError, ValueError, RuntimeError) as exc:
        raise AppError(
            ErrorCode.TOOL_EXECUTION_FAILED, "预设操作失败，请检查目标、权限和执行时限。", status_code=502
        ) from exc

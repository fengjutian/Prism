"""Fixed desktop development operations. No caller-provided paths or shell fragments."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import platform
import shutil
import stat
import sys
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.core.tenancy import DEFAULT_TENANT, current_tenant
from app.models.entities import Agent, ToolDefinition
from app.services.tooling.office.local import local_catalog
from app.services.tooling.workspace import desktop_shell, dev_service, language_tasks, project_tasks, sqlite_tools
from app.services.tooling.workspace.local_directory import (
    authorized_local_directory,
    local_directory_grant_key,
    read_local_bytes,
)

TOOLS = {
    **language_tasks.TOOLS,
    "shell.capabilities": "查看本 Agent 桌面开发工具的授权和限制。",
    "shell.environment": "检查系统、架构和常用开发工具，不返回环境变量。",
    "shell.which": "检查指定开发工具是否在 PATH 中，不执行程序。",
    "shell.project.detect": "识别授权根目录中的项目类型、框架和包管理器。",
    "shell.scripts": "读取授权根目录 package.json 中的脚本，不执行。",
    "shell.install": "审批后在本机安装 Node 项目依赖，禁用安装脚本。需要可信项目。",
    "shell.build": "审批后在本机执行项目 build 脚本。脚本具有本机账户权限。",
    "shell.test": "审批后在本机执行项目 test 脚本。脚本具有本机账户权限。",
    "shell.typecheck": "审批后在本机执行项目 typecheck 脚本。脚本具有本机账户权限。",
    "shell.lint": "审批后在本机执行项目 lint 脚本。脚本具有本机账户权限。",
    "shell.port.allocate": "保留本机回环端口 180 秒，供 shell.dev.start 使用。",
    "shell.dev.start": "审批后执行可信项目的 dev 脚本，使用 shell.port.allocate 返回的端口。最长 10 分钟。",
    "shell.dev.status": "查看本 Agent 当前项目开发服务的进程状态、端口和就绪地址。",
    "shell.dev.logs": "读取本 Agent 当前项目开发服务最近 32 KiB 日志。",
    "shell.dev.stop": "用 shell.dev.status 返回的 service_id 停止本 Agent 的项目服务。",
    "shell.dev.restart": "审批后重启当前项目的开发服务。提供 service_id，沿用原端口并生成新服务 ID。",
    "shell.dev.health": "检查当前项目开发服务的本机 HTTP 状态和延迟，不跟随跳转。",
    "shell.dev.diagnose": "分析当前开发服务的退出码、端口与日志信号，不返回原始日志。",
    "shell.task.start": "审批后在后台运行已授权的 build、test、typecheck 或 lint。每个 Agent 同时最多两个任务。",
    "shell.task.list": "查看当前项目最近的后台任务和任务 ID。",
    "shell.task.status": "按 task_id 查看当前项目后台任务状态和退出码。",
    "shell.task.output": "读取当前项目后台任务最近 32 KiB 输出。",
    "shell.task.cancel": "按 task_id 取消当前项目后台任务。",
    "shell.task.wait": "等待指定后台任务最多 5 秒并返回状态。",
}
SCRIPTS = {
    "shell.build": "build",
    "shell.test": "test",
    "shell.typecheck": "typecheck",
    "shell.lint": "lint",
    "shell.dev.start": "dev",
    "shell.dev.restart": "dev",
}
EXEC = {"shell.install", "shell.task.start", *SCRIPTS, *language_tasks.TOOLS}
WRITES = EXEC | {"shell.port.allocate", "shell.dev.stop", "shell.task.cancel"}
_ORIGINAL_PROGRAMS = ("node", "npm", "pnpm", "yarn", "bun", "python", "python3", "pip", "uv", "cargo", "git")
PROGRAMS = (*_ORIGINAL_PROGRAMS, "go", "java", "javac", "mvn", "gradle")
LOCKS = {
    "pnpm-lock.yaml": "pnpm",
    "yarn.lock": "yarn",
    "bun.lock": "bun",
    "bun.lockb": "bun",
    "package-lock.json": "npm",
}
PARAMS: dict[str, dict[str, Any]] = {
    "shell.which": {"program": {"type": "string", "enum": list(PROGRAMS)}},
    "shell.dev.start": {"port": {"type": "integer", "minimum": 1, "maximum": 65535}},
    "shell.dev.stop": {"service_id": {"type": "string", "pattern": "^[a-f0-9]{32}$"}},
    "shell.dev.restart": {"service_id": {"type": "string", "pattern": "^[a-f0-9]{32}$"}},
    "shell.task.start": {"task": {"type": "string", "enum": list(project_tasks.OPERATIONS)}},
    **{
        f"shell.task.{op}": {"task_id": {"type": "string", "pattern": "^[a-f0-9]{32}$"}}
        for op in ("status", "output", "wait", "cancel")
    },
}


def dependencies(name: str, args: dict) -> tuple[str, ...]:
    if name == "shell.task.start":
        return ("shell." + args["task"],)
    if name == "shell.dev.restart":
        return ("shell.dev.start", "shell.dev.stop")
    return ()


def register(db: Session) -> None:
    if current_tenant() != DEFAULT_TENANT:
        return
    sqlite_tools.register(db)
    local_catalog.register(db)
    which = db.scalar(
        select(ToolDefinition).where(
            ToolDefinition.name == "shell.which", ToolDefinition.execution_type == "builtin"
        )
    )
    if which:
        schema = which.input_schema or {}
        props = schema.get("properties", {})
        program = props.get("program", {})
        if program.get("enum") in (list(_ORIGINAL_PROGRAMS), [*_ORIGINAL_PROGRAMS, "go"]):
            which.input_schema = {
                **schema,
                "properties": {**props, "program": {**program, "enum": list(PROGRAMS)}},
            }
    existing = set(db.scalars(select(ToolDefinition.name).where(ToolDefinition.name.in_(TOOLS))))
    for name, description in TOOLS.items():
        if name in existing:
            continue
        props = PARAMS.get(name, {})
        db.add(
            ToolDefinition(
                name=name,
                description=description,
                execution_type="builtin",
                enabled=True,
                read_only=name not in WRITES,
                requires_approval=name in EXEC,
                timeout_seconds=300 if name in EXEC else 10,
                input_schema={
                    "type": "object",
                    "properties": props,
                    "required": list(props),
                    "additionalProperties": False,
                },
            )
        )
    db.flush()


def local_required() -> AppError:
    return AppError(ErrorCode.POLICY_DENIED, "请授权可编辑工作目录并保存本机受控执行模式。", status_code=403)


def grant_for(db: Session, owner: str) -> str:
    agent = db.get(Agent, owner) if owner and current_tenant() == DEFAULT_TENANT else None
    if (
        not agent
        or agent.local_directory_access not in {"read", "edit"}
        or not agent.local_directory_grant_key
        or agent.local_directory_grant_key != local_directory_grant_key(owner)
    ):
        raise AppError(ErrorCode.POLICY_DENIED, "本地目录授权无效或已变更", status_code=403)
    return agent.local_directory_grant_key


def _package(grant: str) -> tuple[dict, str]:
    raw = read_local_bytes("package.json", grant_key=grant)
    try:
        if len(raw) > 1024 * 1024:
            raise ValueError
        data = json.loads(raw.decode("utf-8-sig"))
        if not isinstance(data, dict) or not isinstance(data.get("scripts", {}), dict):
            raise ValueError
        return data, hashlib.sha256(raw).hexdigest()
    except (ValueError, RecursionError) as exc:
        raise AppError(
            ErrorCode.TOOL_ARGUMENTS_INVALID,
            "请检查项目根目录的 package.json，文件须有效且不超过 1 MiB。",
            status_code=422,
        ) from exc


def _regular(path: Path) -> bool:
    try:
        info = path.lstat()
        return stat.S_ISREG(info.st_mode) and info.st_nlink == 1
    except OSError:
        return False


def _manager(root: Path, data: dict) -> str:
    declared = str(data.get("packageManager", "")).split("@")[0]
    if declared in LOCKS.values():
        return declared
    return next((manager for file, manager in LOCKS.items() if _regular(root / file)), "npm")


def snapshot(db: Session, owner: str, name: str, args: dict) -> dict:
    context = desktop_shell.context(db, owner)
    if not context or context["mode"] != "local":
        raise local_required()
    grant = grant_for(db, owner)
    root = authorized_local_directory(grant)
    if name in language_tasks.TOOLS:
        return {**context, "grant": grant, **language_tasks.plan(name, root, grant)}
    data, digest = _package(grant)
    manager = _manager(root, data)
    if name == "shell.install":
        command = f"{manager} install --ignore-scripts"
        if manager == "npm" and _regular(root / "package-lock.json"):
            command = "npm ci --ignore-scripts"
    else:
        if name == "shell.task.start":
            if args["task"] not in project_tasks.OPERATIONS:
                raise desktop_shell.changed()
            base = dependencies(name, args)[0]
            script = SCRIPTS[base]
            timeouts = db.scalars(
                select(ToolDefinition.timeout_seconds).where(
                    ToolDefinition.name.in_([name, base]), ToolDefinition.enabled.is_(True)
                )
            ).all()
            if len(timeouts) != 2:
                raise desktop_shell.changed()
            context["timeout_ms"] = max(1, min(600000, int(min(timeouts) * 1000)))
        else:
            script = SCRIPTS[name]
        target = data.get("scripts", {}).get(script)
        if not isinstance(target, str) or not target.strip():
            raise AppError(ErrorCode.TOOL_ARGUMENTS_INVALID, f"项目缺少有效的 {script} 脚本。", status_code=422)
        command = f"{manager} run {script}"
        if script == "dev":
            if name == "shell.dev.restart":
                context["service_id"] = args["service_id"]
                port = dev_service.restart_port(owner, grant, args["service_id"])
            else:
                port = int(args["port"])
                dev_service.check_port(owner, grant, port)
            separator = " --" if manager == "npm" else ""
            host = "--hostname" if "next dev" in data["scripts"][script] else "--host"
            command += f"{separator} {host} 127.0.0.1 --port {port}"
            if "vite" in data["scripts"][script].split():
                command += " --strictPort"
    return {**context, "command": command, "manifest": digest, "grant": grant}


def detect(grant: str) -> dict:
    root = authorized_local_directory(grant)
    markers = {
        "package.json": "node",
        **dict.fromkeys(language_tasks.PYTHON_FILES, "python"),
        "Cargo.toml": "rust",
        "go.mod": "go",
        "pom.xml": "maven",
        "build.gradle": "gradle",
        "build.gradle.kts": "gradle",
        "index.html": "static",
    }
    kinds = sorted({kind for path, kind in markers.items() if _regular(root / path)})
    result: dict[str, Any] = {"projects": kinds}
    if "node" in kinds:
        data, _ = _package(grant)
        result["manager"] = _manager(root, data)
        result["frameworks"] = [
            f
            for f in ("vite", "next", "react", "vue", "nuxt", "svelte", "astro", "@angular/core")
            if any(isinstance(data.get(k), dict) and f in data[k] for k in ("dependencies", "devDependencies"))
        ]
    return result


async def execute(db: Session, owner: str, tool: ToolDefinition, args: dict, approved: dict | None) -> dict:
    name = tool.name
    grant = grant_for(db, owner)
    if name in EXEC:
        if not approved or approved != snapshot(db, owner, name, args):
            raise desktop_shell.changed()
        if name not in {"shell.dev.start", "shell.dev.restart", "shell.task.start"}:
            return await desktop_shell.execute(
                db,
                owner,
                approved["command"],
                {key: approved[key] for key in ("mode", "cwd", "revision")},
                tool.timeout_seconds,
            )
    if name == "shell.environment":
        return {
            "os": sys.platform,
            "arch": platform.machine(),
            "shell": "cmd.exe" if os.name == "nt" else "/bin/sh",
            "programs": [program for program in PROGRAMS if shutil.which(program)],
        }
    if name == "shell.which" and args["program"] in PROGRAMS:
        return {"program": args["program"], "available": bool(shutil.which(args["program"]))}
    if name == "shell.project.detect":
        return detect(grant)
    if name == "shell.scripts":
        return {"scripts": _package(grant)[0].get("scripts", {})}
    if name == "shell.port.allocate":
        return dev_service.allocate(owner, grant)
    if name.startswith("shell.dev."):
        return await asyncio.to_thread(dev_service.manage, owner, grant, name, args, approved)
    if name.startswith("shell.task."):
        return await asyncio.to_thread(project_tasks.manage, owner, grant, name, args, approved)
    raise desktop_shell.changed()

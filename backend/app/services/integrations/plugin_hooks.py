"""kind=hook 插件的运行时：工具调用前后的事件钩子。

**协议**（一次调用一个子进程，stdin 一行 JSON / stdout 一行 JSON）：

```json
// 宿主 → 插件
{"event": "before_tool", "plugin": "guard", "agent_id": "agt_...",
 "tool": "executor.run", "arguments": {"command": "ls"}}

// 插件 → 宿主：放行
{"ok": true}
// 插件 → 宿主：拒绝（整次调用变成 policy_denied）
{"ok": true, "deny": "这个 Agent 不许跑 shell"}
// 插件 → 宿主：改写参数（只有 before_tool 生效）
{"ok": true, "arguments": {"command": "ls -la"}}
// 插件 → 宿主：改写结果（只有 after_tool 生效）
{"ok": true, "result": {"redacted": true}}
```

三条取舍，都是刻意的：

1. **默认不启用**。装插件是平台超管的事，但「让它在我的租户里插手工具调用」
   是租户自己的决定（`plugin_hook_bindings`），没有记录就是不启用。
2. **失败放行（fail-open）**。钩子进程崩了、超时了、吐了非法 JSON，
   记一条 warning 然后**继续执行工具**。理由：钩子是「附加的检查」，
   让一个坏钩子把整个租户的工具调用全打瘫，比漏一次检查更糟。
   要强制的检查用策略引擎（`PolicyEngine`），那个是 fail-closed 的。
3. **看不到 secret 明文**。钩子在 secret 占位符解析**之前**运行
   （见 `tool_gateway.execute` 的调用位置），拿到的是模板参数。

隔离级别与工具插件一致：**进程隔离**，不是容器隔离。
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.models.entities import PluginHookBinding
from app.services.integrations.plugins import (
    HOOK_EVENTS,
    PluginSpec,
    discover_plugins,
    find_plugin,
    plugin_process_env,
)
from app.services.plugins.discovery import discover_packages, find_package
from app.services.plugins.models import HookComponent, PluginPackage
from app.services.plugins.runtime import supervisor as plugin_supervisor

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _V3Hook:
    package: PluginPackage
    hook: HookComponent

# 钩子在每一次工具调用上都跑，必须比工具本身快。
MAX_HOOK_TIMEOUT = 5.0
DEFAULT_HOOK_TIMEOUT = 2.0
MAX_HOOK_OUTPUT_BYTES = 128 * 1024


def _binding(db: Session, name: str) -> PluginHookBinding | None:
    return db.scalar(select(PluginHookBinding).where(PluginHookBinding.plugin_name == name))


def bind_hook(db: Session, name: str, events: list[str] | None = None) -> PluginHookBinding:
    """启用一个钩子插件（只在本租户内）。"""
    spec = find_plugin(name)
    if spec is not None:
        if spec.kind != "hook":
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                f"插件 {name} 的 kind 是 {spec.kind}，不是 hook",
                status_code=422,
            )
        declared = list(spec.hook_events or HOOK_EVENTS)
    else:
        package = find_package(name)
        if package is None:
            raise AppError(ErrorCode.NOT_FOUND, f"插件 {name} 不在插件目录里", status_code=404)
        if package.legacy or not package.hooks:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                f"插件 {name} 没有钩子组件",
                status_code=422,
            )
        declared = sorted({event for hook in package.hooks for event in hook.events})

    wanted = list(events) if events is not None else declared
    if not wanted:
        raise AppError(ErrorCode.VALIDATION_ERROR, "至少要订阅一个事件", status_code=422)
    for event in wanted:
        if event not in HOOK_EVENTS:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                f"未知事件 {event}（只支持 {'/'.join(HOOK_EVENTS)}）",
                status_code=422,
            )
        if declared and event not in declared:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                f"插件 {name} 没有声明处理 {event}",
                status_code=422,
            )

    row = _binding(db, name)
    if row is None:
        row = PluginHookBinding(plugin_name=name, events=wanted, enabled=True)
        db.add(row)
    else:
        row.events = wanted
        row.enabled = True
    db.commit()
    db.refresh(row)
    return row


def unbind_hook(db: Session, name: str) -> None:
    row = _binding(db, name)
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND, f"钩子 {name} 没有在本租户启用", status_code=404)
    db.delete(row)
    db.commit()


def list_bindings(db: Session) -> list[PluginHookBinding]:
    return list(db.scalars(select(PluginHookBinding).order_by(PluginHookBinding.plugin_name)).all())


async def _invoke(spec: PluginSpec, payload: dict[str, Any], timeout: float) -> dict[str, Any] | None:
    """跑一次钩子。任何失败都返回 None（fail-open），只记日志。"""
    if not spec.entry:
        return None
    argv = [sys.executable, str((spec.directory / spec.entry).resolve())]
    try:
        process = await asyncio.create_subprocess_exec(
            *argv,
            cwd=str(spec.directory),
            env=plugin_process_env(),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except OSError:
        logger.warning("hook process failed to start", extra={"fields": {"plugin": spec.name}})
        return None

    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(data), timeout=timeout)
    except TimeoutError:
        try:
            process.kill()
            await process.wait()
        except ProcessLookupError:
            pass
        logger.warning(
            "hook timed out, skipped",
            extra={"fields": {"plugin": spec.name, "event": payload.get("event")}},
        )
        return None

    if process.returncode != 0:
        logger.warning(
            "hook exited non-zero, skipped",
            extra={
                "fields": {
                    "plugin": spec.name,
                    "exit_code": process.returncode,
                    "stderr": stderr.decode("utf-8", errors="replace")[:200],
                }
            },
        )
        return None

    if len(stdout) > MAX_HOOK_OUTPUT_BYTES:
        logger.warning("hook output too large, skipped", extra={"fields": {"plugin": spec.name}})
        return None

    text = stdout.decode("utf-8", errors="replace").strip()
    if not text:
        return {}
    first = text.splitlines()[0]
    try:
        body = json.loads(first)
    except json.JSONDecodeError:
        logger.warning("hook returned invalid JSON, skipped", extra={"fields": {"plugin": spec.name}})
        return None
    if not isinstance(body, dict) or body.get("ok") is False:
        logger.warning(
            "hook reported failure, skipped",
            extra={"fields": {"plugin": spec.name, "error": str(body.get("error") or "")[:200]}},
        )
        return None
    return body


def _active_hooks(db: Session, event: str) -> list[PluginSpec | _V3Hook]:
    """当前租户里、订阅了这个事件、且插件仍然存在的钩子。"""
    rows = list_bindings(db)
    if not rows:
        return []
    by_name = {spec.name: spec for spec in discover_plugins() if spec.kind == "hook"}
    v3_packages = {
        package.id: package for package in discover_packages() if not package.legacy and package.hooks
    }
    targets: list[PluginSpec | _V3Hook] = []
    for row in rows:
        if not row.enabled or event not in (row.events or []):
            continue
        spec = by_name.get(row.plugin_name)
        if spec is not None:
            targets.append(spec)
            continue
        package = v3_packages.get(row.plugin_name)
        if package is None:
            # 插件被卸载了但绑定还在：跳过就行，卸载本身不该连带删租户数据。
            continue
        for hook in package.hooks:
            if event in hook.events:
                targets.append(_V3Hook(package, hook))
    return targets


def _hook_timeout(seconds: float | None) -> float:
    return min(float(seconds or DEFAULT_HOOK_TIMEOUT), MAX_HOOK_TIMEOUT)


async def _invoke_v3(target: _V3Hook, payload: dict[str, Any], timeout: float) -> dict[str, Any] | None:
    """跑一次 v3 钩子；任何失败都返回 None（fail-open），与 v2 一致。"""
    try:
        body = await plugin_supervisor().invoke_hook(
            target.package,
            target.hook,
            str(payload.get("event") or ""),
            payload,
            context={"agent_id": payload.get("agent_id")},
            timeout=timeout,
        )
    except Exception:  # noqa: BLE001 - 钩子失败不能把工具调用打瘫
        logger.warning(
            "v3 hook failed, skipped",
            extra={"fields": {"plugin": target.package.id, "hook": target.hook.id}},
            exc_info=True,
        )
        return None
    if not isinstance(body, dict) or body.get("ok") is False:
        logger.warning(
            "v3 hook reported failure, skipped",
            extra={"fields": {"plugin": target.package.id, "hook": target.hook.id}},
        )
        return None
    return body


async def apply_before_tool(
    db: Session, *, agent_id: str | None, tool_name: str, arguments: dict[str, Any]
) -> dict[str, Any]:
    """跑 before_tool 钩子，返回（可能被改写的）参数。

    拒绝时抛 `POLICY_DENIED`，理由是插件给的 `deny` 文案——
    它会被写进 ``tool.invoke`` 审计，所以这句文案是给审计看的人读的。
    """
    current = dict(arguments)
    for target in _active_hooks(db, "before_tool"):
        if isinstance(target, PluginSpec):
            timeout = _hook_timeout(target.timeout_seconds)
            body = await _invoke(
                target,
                {
                    "event": "before_tool",
                    "plugin": target.name,
                    "agent_id": agent_id,
                    "tool": tool_name,
                    "arguments": current,
                },
                timeout,
            )
            plugin_name = target.name
        else:
            timeout = _hook_timeout(target.hook.timeout_seconds)
            body = await _invoke_v3(
                target,
                {
                    "event": "before_tool",
                    "plugin": target.package.id,
                    "hook": target.hook.id,
                    "agent_id": agent_id,
                    "tool": tool_name,
                    "arguments": current,
                },
                timeout,
            )
            plugin_name = f"{target.package.id}.{target.hook.id}"
        if body is None:
            continue
        deny = str(body.get("deny") or "").strip()
        if deny:
            raise AppError(
                ErrorCode.POLICY_DENIED,
                f"被钩子 {plugin_name} 拒绝：{deny[:200]}",
                status_code=403,
                details={"hook": plugin_name},
            )
        rewritten = body.get("arguments")
        if isinstance(rewritten, dict):
            current = rewritten
    return current


async def apply_after_tool(
    db: Session, *, agent_id: str | None, tool_name: str, result: dict[str, Any]
) -> dict[str, Any]:
    """跑 after_tool 钩子；返回值可以替换结果（例如脱敏）。

    失败一律放行：这个钩子跑在工具**已经成功之后**，把它变成失败
    等于让一次正常调用因为「后处理挂了」而报错。
    """
    current = result
    for target in _active_hooks(db, "after_tool"):
        if isinstance(target, PluginSpec):
            timeout = _hook_timeout(target.timeout_seconds)
            body = await _invoke(
                target,
                {
                    "event": "after_tool",
                    "plugin": target.name,
                    "agent_id": agent_id,
                    "tool": tool_name,
                    "result": current,
                },
                timeout,
            )
        else:
            timeout = _hook_timeout(target.hook.timeout_seconds)
            body = await _invoke_v3(
                target,
                {
                    "event": "after_tool",
                    "plugin": target.package.id,
                    "hook": target.hook.id,
                    "agent_id": agent_id,
                    "tool": tool_name,
                    "result": current,
                },
                timeout,
            )
        if body is None:
            continue
        rewritten = body.get("result")
        if isinstance(rewritten, dict):
            current = rewritten
    return current

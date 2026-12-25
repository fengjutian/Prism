"""v3 插件运行时：每个插件包一个懒启动的长驻子进程。

宿主通过 stdin/stdout 上按行分隔的 JSON-RPC 消息与插件进程通信。这里是
「宿主侧」协议实现；插件侧由 packages/prism-plugin-sdk 提供。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
from pathlib import Path
from typing import Any

from app.core.errors import AppError, ErrorCode
from app.services.integrations import plugins as v2
from app.services.plugins.models import HookComponent, PluginPackage, ToolComponent

logger = logging.getLogger(__name__)

PROTOCOL_VERSION = "prism.plugin/3"
START_TIMEOUT_SECONDS = 10.0
MAX_MESSAGE_BYTES = 4 * 1024 * 1024


def default_sdk_path() -> Path:
    configured = (os.environ.get("PRISM_PLUGIN_SDK_PATH") or "").strip()
    if configured:
        return Path(configured).expanduser().resolve()
    return Path(__file__).resolve().parents[4] / "packages" / "prism-plugin-sdk" / "src"


def _python_executable(package: PluginPackage) -> str:
    """优先使用包自己的虚拟环境；没有时回退到当前解释器（开发期）。"""
    if os.name == "nt":
        candidates = [package.directory / ".venv" / "Scripts" / "python.exe"]
    else:
        candidates = [
            package.directory / ".venv" / "bin" / "python",
            package.directory / ".venv" / "bin" / "python3",
        ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return sys.executable


def _process_env(sdk_path: Path) -> dict[str, str]:
    env = v2.plugin_process_env()
    existing = env.get("PYTHONPATH")
    env["PYTHONPATH"] = str(sdk_path) if not existing else f"{sdk_path}{os.pathsep}{existing}"
    return env


class PluginProcess:
    """单个插件包的协议进程。"""

    def __init__(self, package: PluginPackage, sdk_path: Path) -> None:
        self.package = package
        self.sdk_path = sdk_path
        self.process: asyncio.subprocess.Process | None = None
        self._pending: dict[int, asyncio.Future[Any]] = {}
        self._next_id = 0
        self._write_lock = asyncio.Lock()
        self._reader_task: asyncio.Task[None] | None = None
        self._stderr_task: asyncio.Task[None] | None = None
        self._closed = False

    @property
    def alive(self) -> bool:
        return self.process is not None and self.process.returncode is None and not self._closed

    async def start(self) -> None:
        if self.process is not None:
            return
        python = _python_executable(self.package)
        entrypoint = self.package.runtime.entrypoint
        try:
            self.process = await asyncio.create_subprocess_exec(
                python,
                "-m",
                entrypoint,
                cwd=str(self.package.directory),
                env=_process_env(self.sdk_path),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                limit=MAX_MESSAGE_BYTES,
            )
        except OSError as exc:
            raise AppError(
                ErrorCode.PLUGIN_ERROR,
                f"插件进程无法启动：{exc.strerror or exc}",
                status_code=500,
            ) from exc

        self._reader_task = asyncio.create_task(self._read_stdout())
        self._stderr_task = asyncio.create_task(self._read_stderr())
        try:
            result = await self.request(
                "initialize",
                {
                    "protocol": PROTOCOL_VERSION,
                    "plugin": self.package.id,
                    "version": self.package.version,
                },
                timeout=START_TIMEOUT_SECONDS,
            )
        except Exception:
            await self.close()
            raise
        if not isinstance(result, dict) or result.get("protocol") != PROTOCOL_VERSION:
            await self.close()
            raise AppError(
                ErrorCode.PLUGIN_ERROR,
                f"插件 {self.package.id} 的协议版本不匹配",
                status_code=502,
            )

    async def _read_stdout(self) -> None:
        assert self.process is not None and self.process.stdout is not None
        try:
            while True:
                line = await self.process.stdout.readline()
                if not line:
                    break
                text = line.decode("utf-8", errors="replace").strip()
                if not text:
                    continue
                try:
                    message = json.loads(text)
                except json.JSONDecodeError:
                    logger.warning("plugin %s wrote invalid JSON to stdout", self.package.id)
                    continue
                if not isinstance(message, dict):
                    continue
                request_id = message.get("id")
                if request_id not in self._pending:
                    # 通知（流式事件等）暂时只记日志；后续阶段再接入。
                    continue
                future = self._pending.pop(request_id)
                if future.done():
                    continue
                if "error" in message:
                    error = message.get("error") or {}
                    reason = error.get("message") if isinstance(error, dict) else str(error)
                    future.set_exception(
                        AppError(
                            ErrorCode.PLUGIN_ERROR,
                            f"插件返回协议错误：{reason}",
                            status_code=502,
                        )
                    )
                else:
                    future.set_result(message.get("result"))
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - 读取失败要把所有等待中的请求叫醒
            logger.exception("plugin %s stdout reader failed", self.package.id)
        finally:
            self._fail_pending("插件进程已退出")

    async def _read_stderr(self) -> None:
        assert self.process is not None and self.process.stderr is not None
        try:
            while True:
                line = await self.process.stderr.readline()
                if not line:
                    break
                text = line.decode("utf-8", errors="replace").rstrip()
                if text:
                    logger.debug("plugin %s: %s", self.package.id, text)
        except asyncio.CancelledError:
            raise

    def _fail_pending(self, message: str) -> None:
        while self._pending:
            _, future = self._pending.popitem()
            if not future.done():
                future.set_exception(
                    AppError(ErrorCode.PLUGIN_ERROR, message, status_code=502)
                )

    async def _send(self, message: dict[str, Any]) -> None:
        if not self.alive or self.process is None or self.process.stdin is None:
            raise AppError(
                ErrorCode.PLUGIN_ERROR,
                f"插件 {self.package.id} 的进程未运行",
                status_code=502,
            )
        data = (json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8")
        async with self._write_lock:
            self.process.stdin.write(data)
            await self.process.stdin.drain()

    async def request(self, method: str, params: dict[str, Any], *, timeout: float) -> Any:
        if not self.alive:
            raise AppError(
                ErrorCode.PLUGIN_ERROR,
                f"插件 {self.package.id} 的进程未运行",
                status_code=502,
            )
        self._next_id += 1
        request_id = self._next_id
        loop = asyncio.get_running_loop()
        future: asyncio.Future[Any] = loop.create_future()
        self._pending[request_id] = future
        try:
            await self._send(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "method": method,
                    "params": params,
                }
            )
            return await asyncio.wait_for(future, timeout=timeout)
        except TimeoutError:
            self._pending.pop(request_id, None)
            raise
        finally:
            self._pending.pop(request_id, None)

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        process = self.process
        if process is not None and process.returncode is None:
            if process.stdin is not None:
                try:
                    async with self._write_lock:
                        process.stdin.write(
                            (json.dumps({"jsonrpc": "2.0", "id": 0, "method": "shutdown"}) + "\n").encode()
                        )
                        await process.stdin.drain()
                except (OSError, RuntimeError):
                    pass
            try:
                await asyncio.wait_for(process.wait(), timeout=2)
            except TimeoutError:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
                try:
                    await asyncio.wait_for(process.wait(), timeout=5)
                except TimeoutError:
                    logger.warning("plugin %s did not exit after kill", self.package.id)
        self._fail_pending("插件进程已关闭")
        for task in (self._reader_task, self._stderr_task):
            if task is not None:
                task.cancel()
        await asyncio.gather(
            *(task for task in (self._reader_task, self._stderr_task) if task is not None),
            return_exceptions=True,
        )


class PluginSupervisor:
    """管理所有 v3 插件进程；进程按插件包 id 复用。"""

    def __init__(self, sdk_path: Path | None = None) -> None:
        self.sdk_path = sdk_path or default_sdk_path()
        self._processes: dict[str, PluginProcess] = {}

    async def _process(self, package: PluginPackage) -> PluginProcess:
        if package.legacy:
            raise AppError(
                ErrorCode.PLUGIN_ERROR,
                f"插件 {package.id} 是 v2 插件，不能走 v3 运行时",
                status_code=500,
            )
        existing = self._processes.get(package.id)
        if existing is not None and existing.alive:
            return existing
        if existing is not None:
            await existing.close()
        process = PluginProcess(package, self.sdk_path)
        await process.start()
        self._processes[package.id] = process
        return process

    async def _drop(self, package_id: str) -> None:
        process = self._processes.pop(package_id, None)
        if process is not None:
            await process.close()

    async def invoke_tool(
        self,
        package: PluginPackage,
        tool: ToolComponent,
        arguments: dict[str, Any],
        *,
        config: dict[str, Any] | None = None,
        context: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> Any:
        process = await self._process(package)
        effective_timeout = timeout or tool.timeout_seconds or package.runtime.timeout_seconds
        try:
            result = await process.request(
                "invoke",
                {
                    "component": "tool",
                    "id": tool.id,
                    "arguments": arguments,
                    "config": dict(config or {}),
                    "context": dict(context or {}),
                },
                timeout=effective_timeout,
            )
        except TimeoutError as exc:
            await self._drop(package.id)
            raise AppError(
                ErrorCode.TOOL_TIMEOUT,
                f"插件 {package.id} 执行超时（{effective_timeout:g}s）",
                status_code=504,
            ) from exc
        if isinstance(result, dict) and result.get("ok") is False:
            message = str(result.get("error") or "插件返回失败")
            raise AppError(
                ErrorCode.TOOL_EXECUTION_FAILED,
                f"插件返回错误：{message}",
                status_code=502,
            )
        if isinstance(result, dict) and result.get("ok") is True:
            return result.get("result")
        return result

    async def invoke_hook(
        self,
        package: PluginPackage,
        hook: HookComponent,
        event: str,
        payload: dict[str, Any],
        *,
        config: dict[str, Any] | None = None,
        context: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        process = await self._process(package)
        effective_timeout = timeout or hook.timeout_seconds or 2.0
        try:
            result = await process.request(
                "invoke",
                {
                    "component": "hook",
                    "id": hook.id,
                    "event": event,
                    "payload": payload,
                    "config": dict(config or {}),
                    "context": dict(context or {}),
                },
                timeout=effective_timeout,
            )
        except TimeoutError as exc:
            await self._drop(package.id)
            raise AppError(
                ErrorCode.TOOL_TIMEOUT,
                f"钩子 {package.id} 执行超时（{effective_timeout:g}s）",
                status_code=504,
            ) from exc
        if not isinstance(result, dict):
            raise AppError(ErrorCode.PLUGIN_ERROR, "钩子返回的不是对象", status_code=502)
        if result.get("ok") is False:
            message = str(result.get("error") or "钩子返回失败")
            raise AppError(ErrorCode.PLUGIN_ERROR, f"钩子返回错误：{message}", status_code=502)
        return result

    async def close(self) -> None:
        processes = list(self._processes.values())
        self._processes.clear()
        for process in processes:
            await process.close()


_supervisor: PluginSupervisor | None = None


def supervisor() -> PluginSupervisor:
    """进程内单例；应用关闭时由 lifespan 调 ``close()``。"""
    global _supervisor
    if _supervisor is None:
        _supervisor = PluginSupervisor()
    return _supervisor


async def close_supervisor() -> None:
    global _supervisor
    if _supervisor is not None:
        await _supervisor.close()
        _supervisor = None

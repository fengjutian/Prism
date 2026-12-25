"""v3 插件运行时：每个插件包一个懒启动的长驻子进程。

宿主通过 stdin/stdout 上按行分隔的 JSON-RPC 消息与插件进程通信。这里是
「宿主侧」协议实现；插件侧由 packages/prism-plugin-sdk 提供。
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.services.integrations import plugins as v2
from app.services.plugins.models import HookComponent, PluginPackage, ToolComponent

logger = logging.getLogger(__name__)

PROTOCOL_VERSION = "prism.plugin/3"
START_TIMEOUT_SECONDS = 10.0
MAX_MESSAGE_BYTES = 4 * 1024 * 1024
VENV_DIRNAME = ".venv"
REQUIREMENTS_MARKER = ".prism-requirements.sha256"
INSTALL_TIMEOUT_SECONDS = 300.0
ERROR_TAIL_CHARS = 400

_environment_locks: dict[str, asyncio.Lock] = {}


def _venv_python_path(package: PluginPackage) -> Path:
    venv = package.directory / VENV_DIRNAME
    if os.name == "nt":
        return venv / "Scripts" / "python.exe"
    return venv / "bin" / "python"


def _tail(text: str) -> str:
    return text.strip()[-ERROR_TAIL_CHARS:]


async def _run_command(
    argv: list[str],
    *,
    cwd: Path,
    timeout: float,
) -> tuple[int, str, str]:
    def run() -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            argv,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )

    try:
        completed = await asyncio.to_thread(run)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise AppError(
            ErrorCode.PLUGIN_ERROR,
            f"插件环境命令执行失败：{exc}",
            status_code=500,
        ) from exc
    return completed.returncode, completed.stdout, completed.stderr


async def ensure_plugin_environment(package: PluginPackage) -> None:
    """为声明了 requirements.txt 的 v3 插件准备独立虚拟环境。

    虚拟环境建在插件目录的 ``.venv`` 下；依赖安装由平台超管放进来的清单触发，
    租户管理员不能修改。``PLUGIN_INSTALL_DEPENDENCIES=false`` 时只复用已有环境，
    不会联网安装。
    """
    if package.legacy or not package.requirements:
        return

    lock = _environment_locks.setdefault(package.id, asyncio.Lock())
    async with lock:
        venv_python = _venv_python_path(package)
        if not venv_python.is_file():
            if not settings.plugin_install_dependencies:
                raise AppError(
                    ErrorCode.PLUGIN_ERROR,
                    f"插件 {package.id} 声明了 {package.requirements}，但没有虚拟环境且未启用依赖安装",
                    status_code=500,
                )
            code, _stdout, stderr = await _run_command(
                [sys.executable, "-m", "venv", str(package.directory / VENV_DIRNAME)],
                cwd=package.directory,
                timeout=INSTALL_TIMEOUT_SECONDS,
            )
            if code != 0 or not venv_python.is_file():
                raise AppError(
                    ErrorCode.PLUGIN_ERROR,
                    f"创建插件 {package.id} 虚拟环境失败：{_tail(stderr)}",
                    status_code=500,
                )

        requirements_path = package.directory / package.requirements
        try:
            digest = hashlib.sha256(requirements_path.read_bytes()).hexdigest()
        except OSError as exc:
            raise AppError(
                ErrorCode.PLUGIN_ERROR,
                f"读取插件 {package.id} 的 {package.requirements} 失败：{exc}",
                status_code=500,
            ) from exc

        marker = package.directory / VENV_DIRNAME / REQUIREMENTS_MARKER
        try:
            installed = marker.read_text(encoding="utf-8").strip()
        except OSError:
            installed = ""
        if installed == digest:
            return

        if not settings.plugin_install_dependencies:
            raise AppError(
                ErrorCode.PLUGIN_ERROR,
                f"插件 {package.id} 的依赖尚未安装，且未启用依赖安装",
                status_code=500,
            )
        code, _stdout, stderr = await _run_command(
            [
                str(venv_python),
                "-m",
                "pip",
                "install",
                "--disable-pip-version-check",
                "-r",
                str(requirements_path),
            ],
            cwd=package.directory,
            timeout=INSTALL_TIMEOUT_SECONDS,
        )
        if code != 0:
            raise AppError(
                ErrorCode.PLUGIN_ERROR,
                f"安装插件 {package.id} 的依赖失败：{_tail(stderr)}",
                status_code=500,
            )
        marker.write_text(digest, encoding="utf-8")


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

    @property
    def is_idle(self) -> bool:
        return not self._pending

    async def start(self) -> None:
        if self.process is not None:
            return
        await ensure_plugin_environment(self.package)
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
                future.set_exception(AppError(ErrorCode.PLUGIN_ERROR, message, status_code=502))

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
                with contextlib.suppress(ProcessLookupError):
                    process.kill()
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
        self._idle_tasks: dict[str, asyncio.Task[None]] = {}

    @property
    def active_packages(self) -> tuple[str, ...]:
        return tuple(self._processes)

    def _cancel_idle(self, package_id: str) -> None:
        task = self._idle_tasks.pop(package_id, None)
        if task is not None and not task.done():
            task.cancel()

    def _schedule_idle(self, package: PluginPackage) -> None:
        self._cancel_idle(package.id)
        delay = package.runtime.idle_timeout_seconds
        if delay <= 0 or package.id not in self._processes:
            return
        self._idle_tasks[package.id] = asyncio.create_task(self._idle_close(package.id, delay))

    async def _idle_close(self, package_id: str, delay: float) -> None:
        await asyncio.sleep(delay)
        process = self._processes.get(package_id)
        if process is None or not process.is_idle:
            return
        self._processes.pop(package_id, None)
        await process.close()
        self._idle_tasks.pop(package_id, None)

    async def _process(self, package: PluginPackage) -> PluginProcess:
        if package.legacy:
            raise AppError(
                ErrorCode.PLUGIN_ERROR,
                f"插件 {package.id} 是 v2 插件，不能走 v3 运行时",
                status_code=500,
            )
        self._cancel_idle(package.id)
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
        self._cancel_idle(package_id)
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
        self._cancel_idle(package.id)
        effective_timeout = timeout or tool.timeout_seconds or package.runtime.timeout_seconds
        try:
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
        finally:
            self._schedule_idle(package)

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
        self._cancel_idle(package.id)
        effective_timeout = timeout or hook.timeout_seconds or 2.0
        try:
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
        finally:
            self._schedule_idle(package)

    async def close(self) -> None:
        idle_tasks = list(self._idle_tasks.values())
        self._idle_tasks.clear()
        for task in idle_tasks:
            task.cancel()
        if idle_tasks:
            await asyncio.gather(*idle_tasks, return_exceptions=True)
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

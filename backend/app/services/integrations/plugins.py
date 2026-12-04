"""插件化工具协议：本地插件目录里的可发现工具。

一个插件是插件目录下的一个子目录，里面放一份 `plugin.json` 清单和它的实现。
平台**只负责发现与执行**，不负责安装、上传与市场——插件目录只能由运维放东西。

安全边界（与 MCP 同一套立场，见 docs/features/tools/plugin-protocol.md）：

- 插件清单里的 ``command`` 属于运维配置，数据库里**只存插件名**；
- 平台没有"安装插件"的 API，管理员不能通过接口指定要跑的命令；
- 插件子进程**拿不到主进程的环境变量**——不传 ``os.environ``，
  只给 PATH 等少数几个，数据库连接串与模型密钥不会漏给插件。

隔离级别是**进程隔离**：插件崩了不影响主进程，但它仍以宿主用户身份运行、
能读文件、能联网。需要容器级隔离的场景用 ``execution_type=executor``。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.services.tooling.tool_registry import assert_valid_schema

logger = logging.getLogger(__name__)

# 工具名规则与 dto.py 的 TOOL_NAME_PATTERN 保持一致：插件注册后就是普通工具，
# 名字必须过同一道校验，否则会出现"插件能发现但注册不进去"的夹缝。
PLUGIN_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_.-]{1,63}$")
MANIFEST_FILENAME = "plugin.json"
MAX_DESCRIPTION = 2000
MAX_TIMEOUT_SECONDS = 60.0
DEFAULT_TIMEOUT_SECONDS = 10.0
# 错误信息里回显插件自己的报错，最多这么多字符
MAX_ERROR_CHARS = 400

# 前端渲染宿主支持的内置渲染器。**白名单式**：插件只能声明这几种之一，
# 不能自带前端代码——那需要 iframe + sandbox，而本项目前端还没有那套设施
# （见 docs/features/tools/plugin-protocol.md §「UI 渲染宿主」）。
#
# 只用 antd + 原生标签能画出来的东西，不引新的前端依赖：
# json（默认）/ table（表格）/ keyvalue（键值表）/ text（纯文本）。
PLUGIN_RENDERERS = ("json", "table", "keyvalue", "text")
DEFAULT_RENDERER = "json"


@dataclass(frozen=True)
class PluginSpec:
    """一份合法的插件清单。"""

    name: str
    description: str
    version: str
    input_schema: dict[str, Any]
    permissions: list[str]
    timeout_seconds: float
    read_only: bool
    requires_approval: bool
    command: list[str]
    directory: Path
    renderer: str = ""

    def to_dict(self) -> dict[str, Any]:
        """给前端看的描述。不含命令行——那是运维配置，不必暴露给界面。"""
        return {
            "name": self.name,
            "description": self.description,
            "version": self.version,
            "input_schema": self.input_schema,
            "permissions": self.permissions,
            "timeout_seconds": self.timeout_seconds,
            "read_only": self.read_only,
            "requires_approval": self.requires_approval,
            "ui": {"renderer": self.renderer} if self.renderer else {},
        }


def plugin_root() -> Path:
    """插件根目录。配置为空时用仓库内置的 ``backend/plugins``。"""
    configured = (settings.plugin_dir or "").strip()
    if configured:
        return Path(configured).expanduser()
    return Path(__file__).resolve().parents[3] / "plugins"


def _build_spec(data: dict[str, Any], directory: Path) -> PluginSpec:
    """把清单原始数据校验成 PluginSpec，不合法就抛 AppError。"""
    if "env" in data:
        # 插件拿不到主进程的环境变量是刻意的安全边界。这里显式拒绝，
        # 而不是"悄悄忽略"——否则插件作者会以为它生效了。
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "插件清单不允许声明 env：插件进程拿不到主进程的环境变量",
        )

    name = str(data.get("name") or "").strip()
    if not PLUGIN_NAME_PATTERN.match(name):
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"插件名不合法（{PLUGIN_NAME_PATTERN.pattern}）：{name!r}",
        )

    description = str(data.get("description") or "")[:MAX_DESCRIPTION]

    schema = data.get("input_schema")
    if not isinstance(schema, dict):
        raise AppError(ErrorCode.VALIDATION_ERROR, "插件清单缺少 input_schema")
    assert_valid_schema(schema)

    permissions = data.get("permissions") or []
    if not isinstance(permissions, list) or not all(isinstance(item, str) for item in permissions):
        raise AppError(ErrorCode.VALIDATION_ERROR, "插件清单的 permissions 必须是字符串数组")

    try:
        timeout = float(data.get("timeout_seconds") or DEFAULT_TIMEOUT_SECONDS)
    except (TypeError, ValueError) as exc:
        raise AppError(ErrorCode.VALIDATION_ERROR, "插件清单的 timeout_seconds 不是数字") from exc
    if not 0 < timeout <= MAX_TIMEOUT_SECONDS:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"插件清单的 timeout_seconds 必须在 (0, {MAX_TIMEOUT_SECONDS:g}] 之间",
        )

    command = data.get("command")
    if (
        not isinstance(command, list)
        or not command
        or not all(isinstance(part, str) and part.strip() for part in command)
    ):
        raise AppError(ErrorCode.VALIDATION_ERROR, "插件清单的 command 必须是非空字符串数组")

    renderer = _read_renderer(data.get("ui"))

    return PluginSpec(
        name=name,
        description=description,
        version=str(data.get("version") or ""),
        input_schema=schema,
        permissions=[str(item) for item in permissions],
        timeout_seconds=timeout,
        read_only=bool(data.get("read_only") or False),
        requires_approval=bool(data.get("requires_approval") or False),
        command=[part.strip() for part in command],
        directory=directory,
        renderer=renderer,
    )


def _read_renderer(ui: Any) -> str:
    """读清单里的 ``ui.renderer``，返回白名单内的渲染器名。

    写错的渲染器名**不废掉整个插件**——渲染器是展示层的事，
    工具能执行比画得好看重要。降级成默认渲染器并记一条日志，
    前端就会按 JSON 展示结果。
    """
    if ui is None:
        return ""
    if not isinstance(ui, dict):
        logger.warning("插件清单的 ui 必须是对象，已忽略")
        return ""
    renderer = str(ui.get("renderer") or "").strip()
    if not renderer:
        return ""
    if renderer not in PLUGIN_RENDERERS:
        logger.warning(
            "插件声明了未知的 ui.renderer，已降级为默认渲染器",
            extra={"fields": {"renderer": renderer, "supported": list(PLUGIN_RENDERERS)}},
        )
        return ""
    return renderer


def _load_manifest(directory: Path) -> PluginSpec | None:
    """读一个插件目录的清单。坏插件返回 None——一个坏插件不该拖垮整个目录。"""
    manifest_path = directory / MANIFEST_FILENAME
    try:
        raw = manifest_path.read_text(encoding="utf-8")
    except OSError as exc:
        logger.warning("plugin manifest unreadable: %s (%s)", manifest_path, exc.strerror)
        return None

    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        logger.warning("plugin manifest is not valid JSON: %s (%s)", manifest_path, exc.msg)
        return None

    if not isinstance(data, dict):
        logger.warning("plugin manifest must be a JSON object: %s", manifest_path)
        return None

    try:
        return _build_spec(data, directory)
    except AppError as exc:
        logger.warning("plugin manifest rejected: %s (%s)", manifest_path, exc.message)
        return None


def load_plugin_spec(directory: Path) -> PluginSpec | None:
    """读一个插件目录的清单；坏插件返回 None。

    给市场模块用：市场条目也是「一个装着 plugin.json 的目录」，
    校验口径必须和插件目录**完全一致**，否则会出现「市场里能看见、
    装上却不被认」的条目。
    """
    return _load_manifest(directory)


def discover_plugins() -> list[PluginSpec]:
    """扫描插件目录，返回全部合法插件。

    **每次现扫**：插件目录很小（几十个子目录），扫盘是毫秒级；不缓存就不会
    有"改了插件文件但平台还认旧清单"的陈旧问题。代价是每个调用都要读一遍盘。
    """
    root = plugin_root()
    if not root.is_dir():
        return []

    specs: list[PluginSpec] = []
    seen: dict[str, Path] = {}
    for child in sorted(root.iterdir()):
        if not child.is_dir():
            continue
        spec = _load_manifest(child)
        if spec is None:
            continue
        if spec.name in seen:
            # 同名插件是配置错误：执行时要按名字找插件，两个都叫同一个名字就没有
            # 唯一答案。按目录序取第一个，并明确记一笔，不静默处理。
            logger.error(
                "duplicate plugin name %s in %s and %s; keeping %s",
                spec.name,
                seen[spec.name],
                child,
                seen[spec.name],
            )
            continue
        seen[spec.name] = child
        specs.append(spec)
    return specs


def find_plugin(name: str) -> PluginSpec | None:
    """按名字找插件。找不到返回 None——调用方负责报错。"""
    for spec in discover_plugins():
        if spec.name == name:
            return spec
    return None


def _looks_like_path(part: str) -> bool:
    return "/" in part or "\\" in part or part.startswith(".")


def _resolve_argv(spec: PluginSpec) -> list[str]:
    """argv[0] 若是路径就相对插件目录解析；其余参数靠 cwd 相对解析。"""
    argv = list(spec.command)
    if _looks_like_path(argv[0]):
        argv[0] = str((spec.directory / argv[0]).resolve())
    return argv


def _plugin_env() -> dict[str, str]:
    """插件子进程的环境变量。

    **刻意不传 os.environ**：插件因此拿不到数据库连接串、模型 API Key
    这些主进程里的敏感配置。只给运行程序必需的少数几个。
    """
    env = {
        "PATH": os.environ.get("PATH", ""),
        # 管道里的 Python 默认用系统代码页输出，Windows 上会把中文变成乱码；
        # 显式指定 UTF-8，避免插件返回值在解码时变成乱码。
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUNBUFFERED": "1",
    }
    if os.name == "nt":
        # Windows 上没有 SYSTEMROOT 很多东西起不来（socket 初始化会失败）。
        for key in ("SYSTEMROOT", "SystemRoot", "COMSPEC", "PATHEXT", "TEMP", "TMP"):
            value = os.environ.get(key)
            if value:
                env[key] = value
    return env


async def _kill(process: asyncio.subprocess.Process) -> None:
    """超时后收掉插件进程，不留孤儿。"""
    try:
        process.kill()
    except ProcessLookupError:
        return
    try:
        await asyncio.wait_for(process.wait(), timeout=5)
    except TimeoutError:
        logger.warning("plugin process did not exit after kill")


async def run_plugin(
    spec: PluginSpec,
    arguments: dict[str, Any],
    *,
    timeout: float,
) -> dict[str, Any]:
    """执行一次插件调用，返回插件给出的结果对象。

    协议：stdin 收一行 JSON（``{"arguments": {...}}``），stdout 回一行 JSON
    （``{"ok": true, "result": {...}}`` 或 ``{"ok": false, "error": "..."}``）。
    """
    argv = _resolve_argv(spec)
    try:
        process = await asyncio.create_subprocess_exec(
            *argv,
            cwd=str(spec.directory),
            env=_plugin_env(),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except OSError as exc:
        raise AppError(
            ErrorCode.PLUGIN_ERROR,
            f"插件进程无法启动：{exc.strerror or exc}",
            status_code=500,
        ) from exc

    payload = json.dumps({"arguments": arguments}, ensure_ascii=False).encode("utf-8")
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(payload), timeout=timeout)
    except TimeoutError as exc:
        await _kill(process)
        raise AppError(
            ErrorCode.TOOL_TIMEOUT,
            f"插件执行超时（{timeout:g}s）",
            status_code=504,
        ) from exc

    stderr_text = stderr.decode("utf-8", errors="replace").strip()
    if process.returncode != 0:
        detail = stderr_text[:MAX_ERROR_CHARS]
        raise AppError(
            ErrorCode.PLUGIN_ERROR,
            f"插件退出码 {process.returncode}" + (f"：{detail}" if detail else ""),
            status_code=502,
        )

    return parse_plugin_result(stdout, stderr_text)


def parse_plugin_result(stdout: bytes, stderr_text: str) -> dict[str, Any]:
    limit = settings.plugin_max_output_bytes
    if len(stdout) > limit:
        raise AppError(
            ErrorCode.PLUGIN_ERROR,
            f"插件返回超过上限（{limit} 字节）",
            status_code=502,
        )

    text = stdout.decode("utf-8", errors="replace").strip()
    if not text:
        detail = stderr_text[:MAX_ERROR_CHARS]
        raise AppError(
            ErrorCode.PLUGIN_ERROR,
            "插件没有返回结果" + (f"：{detail}" if detail else ""),
            status_code=502,
        )

    lines = [line for line in text.splitlines() if line.strip()]
    if len(lines) != 1:
        raise AppError(
            ErrorCode.PLUGIN_ERROR,
            "插件 stdout 必须只有一行 JSON（日志请写 stderr）",
            status_code=502,
        )

    try:
        body = json.loads(lines[0])
    except json.JSONDecodeError as exc:
        raise AppError(
            ErrorCode.PLUGIN_ERROR,
            "插件返回的不是合法 JSON",
            status_code=502,
        ) from exc

    if not isinstance(body, dict):
        raise AppError(ErrorCode.PLUGIN_ERROR, "插件返回的 JSON 必须是对象", status_code=502)

    if body.get("ok") is not True:
        message = str(body.get("error") or "插件返回失败")
        raise AppError(
            ErrorCode.TOOL_EXECUTION_FAILED,
            f"插件返回错误：{message[:MAX_ERROR_CHARS]}",
            status_code=502,
        )

    result = body.get("result")
    if result is None:
        result = {}
    if not isinstance(result, dict):
        raise AppError(ErrorCode.PLUGIN_ERROR, "插件的 result 必须是 JSON 对象", status_code=502)
    return result

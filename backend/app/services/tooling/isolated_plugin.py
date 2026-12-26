"""Run standalone Python plugins in the no-network executor."""

from __future__ import annotations

import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.services.execution.executor_client import ExecutorClient
from app.services.execution.executor_policy import validate_image
from app.services.integrations.plugins import PluginSpec, parse_plugin_result

_SCRIPT = re.compile(r"[A-Za-z0-9_-]+\.py")
_MAX_SOURCE_BYTES = 256 * 1024
_BOOTSTRAP = (
    "import runpy, sys\n"
    "sys.argv = ['/workspace/plugin.py']\n"
    "with open('/workspace/request.json', encoding='utf-8') as sys.stdin:\n"
    "    runpy.run_path(sys.argv[0], run_name='__main__')\n"
)


def offline_executor_available() -> bool:
    return (
        settings.executor_enabled
        and settings.executor_sandbox_backend in {"docker", "gvisor", "bwrap", "oci", "auto"}
        and (settings.executor_network_mode or "none").strip().lower() == "none"
    )


def isolated_plugin_entry(spec: PluginSpec) -> Path | None:
    if not offline_executor_available() or len(spec.command) != 2:
        return None
    executable, name = spec.command
    if executable not in {"python", "python3"} or not _SCRIPT.fullmatch(name):
        return None
    try:
        directory = spec.directory.resolve(strict=True)
        entry = directory / name
        if entry.resolve(strict=True) != entry or not entry.is_file():
            return None
        return entry
    except (OSError, RuntimeError):
        return None


async def run_isolated_plugin(
    spec: PluginSpec,
    arguments: dict[str, Any],
    *,
    timeout: float,
) -> dict[str, Any]:
    entry = isolated_plugin_entry(spec)
    if entry is None:
        raise AppError(ErrorCode.POLICY_DENIED, "插件不支持当前目录隔离环境", status_code=403)
    with entry.open("rb") as source:
        script = source.read(_MAX_SOURCE_BYTES + 1)
    if len(script) > _MAX_SOURCE_BYTES:
        raise AppError(ErrorCode.PLUGIN_ERROR, "插件入口文件超过隔离执行上限", status_code=422)

    with TemporaryDirectory(prefix="agent-plugin-", dir=settings.executor_workdir or None) as temp:
        workspace = Path(temp)
        (workspace / "plugin.py").write_bytes(script)
        (workspace / "request.json").write_text(
            json.dumps({"arguments": arguments}, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        run = await ExecutorClient().run(
            tool_name=spec.name,
            runtime="python",
            command=_BOOTSTRAP,
            image=validate_image(settings.executor_image),
            timeout_seconds=timeout,
            workspace_dir=workspace,
            require_offline=True,
        )
        if run.status != "succeeded" or run.exit_code != 0:
            raise AppError(ErrorCode.PLUGIN_ERROR, "隔离插件执行失败", status_code=502)
        if run.stdout_binary or run.stdout_truncated:
            raise AppError(ErrorCode.PLUGIN_ERROR, "隔离插件返回了二进制或截断的结果", status_code=502)
        return parse_plugin_result(run.stdout.encode("utf-8"), run.stderr)

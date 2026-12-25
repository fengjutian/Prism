"""v3 插件运行时：长驻进程、工具/钩子调用、超时与进程复用。"""

from __future__ import annotations

import asyncio
import dataclasses
from pathlib import Path

import pytest
import yaml

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.services.integrations.plugins import PluginSpec
from app.services.plugins.legacy import legacy_package
from app.services.plugins.manifest import load_manifest
from app.services.plugins.runtime import (
    REQUIREMENTS_MARKER,
    PluginSupervisor,
    _venv_python_path,
    ensure_plugin_environment,
)

SCHEMA = {"type": "object", "properties": {"text": {"type": "string"}}}


def _write(directory: Path, files: dict[str, str]) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        target = directory / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return directory


def _package(tmp_path: Path, *, idle_timeout_seconds: float | None = None) -> Path:
    runtime: dict = {"entrypoint": "main", "timeout_seconds": 30}
    if idle_timeout_seconds is not None:
        runtime["idle_timeout_seconds"] = idle_timeout_seconds
    manifest = {
        "apiVersion": "prism.plugin/v3",
        "id": "runtime_demo",
        "version": "0.1.0",
        "runtime": runtime,
        "components": {
            "tools": ["tools/echo.yaml", "tools/slow.yaml"],
            "hooks": ["hooks/guard.yaml"],
        },
    }
    echo = {"id": "echo", "entry": "tools/echo.py", "class": "EchoTool", "input_schema": SCHEMA}
    slow = {"id": "slow", "entry": "tools/slow.py", "class": "SlowTool", "input_schema": SCHEMA}
    guard = {
        "id": "guard",
        "entry": "hooks/guard.py",
        "class": "GuardHook",
        "events": ["before_tool"],
        "timeout_seconds": 2,
    }
    return _write(
        tmp_path / "runtime_demo",
        {
            "manifest.yaml": yaml.safe_dump(manifest, sort_keys=False),
            "main.py": "from prism_plugin import Plugin\n\nif __name__ == '__main__':\n    Plugin().run()\n",
            "tools/echo.yaml": yaml.safe_dump(echo, sort_keys=False),
            "tools/echo.py": (
                "import os\n\n"
                "from prism_plugin import Tool\n\n\n"
                "class EchoTool(Tool):\n"
                "    def invoke(self, arguments, config, context):\n"
                "        return {'arguments': arguments, 'config': config, 'pid': os.getpid()}\n"
            ),
            "tools/slow.yaml": yaml.safe_dump(slow, sort_keys=False),
            "tools/slow.py": (
                "import asyncio\n\n"
                "from prism_plugin import Tool\n\n\n"
                "class SlowTool(Tool):\n"
                "    async def invoke(self, arguments, config, context):\n"
                "        await asyncio.sleep(5)\n"
                "        return {'done': True}\n"
            ),
            "hooks/guard.yaml": yaml.safe_dump(guard, sort_keys=False),
            "hooks/guard.py": (
                "from prism_plugin import Hook\n\n\n"
                "class GuardHook(Hook):\n"
                "    def handle(self, event, payload, config, context):\n"
                "        return {'ok': True, 'deny': 'blocked'}\n"
            ),
        },
    )


def _tool(package, tool_id: str):
    return next(tool for tool in package.tools if tool.id == tool_id)


def test_tool_and_hook_round_trip_and_process_reuse(tmp_path):
    package = load_manifest(_package(tmp_path))

    async def scenario():
        supervisor = PluginSupervisor()
        try:
            first = await supervisor.invoke_tool(
                package,
                _tool(package, "echo"),
                {"text": "hi"},
                config={"prefix": "x"},
                context={"agent_id": "agt_1"},
            )
            second = await supervisor.invoke_tool(package, _tool(package, "echo"), {"text": "again"})
            assert first["arguments"] == {"text": "hi"}
            assert first["config"] == {"prefix": "x"}
            assert first["pid"] == second["pid"]

            hook = await supervisor.invoke_hook(
                package,
                package.hooks[0],
                "before_tool",
                {"tool": "executor.run", "arguments": {"command": "ls"}},
            )
            assert hook == {"ok": True, "deny": "blocked"}
        finally:
            await supervisor.close()

    asyncio.run(scenario())


def test_unknown_component_returns_tool_failure(tmp_path):
    package = load_manifest(_package(tmp_path))
    missing = dataclasses.replace(_tool(package, "echo"), id="does_not_exist")

    async def scenario():
        supervisor = PluginSupervisor()
        try:
            with pytest.raises(AppError) as excinfo:
                await supervisor.invoke_tool(package, missing, {})
            assert excinfo.value.code == ErrorCode.TOOL_EXECUTION_FAILED
        finally:
            await supervisor.close()

    asyncio.run(scenario())


def test_timeout_kills_the_plugin_process(tmp_path):
    package = load_manifest(_package(tmp_path))

    async def scenario():
        supervisor = PluginSupervisor()
        try:
            with pytest.raises(AppError) as excinfo:
                await supervisor.invoke_tool(package, _tool(package, "slow"), {}, timeout=0.2)
            assert excinfo.value.code == ErrorCode.TOOL_TIMEOUT
        finally:
            await supervisor.close()

    asyncio.run(scenario())


def test_idle_process_is_reclaimed_and_restarted(tmp_path):
    package = load_manifest(_package(tmp_path, idle_timeout_seconds=0.1))

    async def scenario():
        supervisor = PluginSupervisor()
        try:
            first = await supervisor.invoke_tool(package, _tool(package, "echo"), {"text": "a"})
            assert package.id in supervisor.active_packages
            await asyncio.sleep(0.4)
            assert package.id not in supervisor.active_packages
            second = await supervisor.invoke_tool(package, _tool(package, "echo"), {"text": "b"})
            assert second["pid"] != first["pid"]
        finally:
            await supervisor.close()

    asyncio.run(scenario())


def test_requirements_create_venv_and_install_marker(tmp_path):
    directory = _package(tmp_path)
    (directory / "requirements.txt").write_text("", encoding="utf-8")
    package = load_manifest(directory)
    assert package.requirements == "requirements.txt"

    asyncio.run(ensure_plugin_environment(package))

    assert _venv_python_path(package).is_file()
    assert (directory / ".venv" / REQUIREMENTS_MARKER).is_file()


def test_dependency_install_can_be_disabled(tmp_path, monkeypatch):
    directory = _package(tmp_path)
    (directory / "requirements.txt").write_text("", encoding="utf-8")
    package = load_manifest(directory)
    monkeypatch.setattr(settings, "plugin_install_dependencies", False)

    async def scenario():
        with pytest.raises(AppError) as excinfo:
            await ensure_plugin_environment(package)
        assert excinfo.value.code == ErrorCode.PLUGIN_ERROR
        assert "未启用依赖安装" in excinfo.value.message

    asyncio.run(scenario())


def test_legacy_package_is_rejected(tmp_path):
    spec = PluginSpec(
        name="legacy",
        description="",
        version="1.0.0",
        input_schema=SCHEMA,
        permissions=[],
        timeout_seconds=10,
        read_only=False,
        requires_approval=False,
        command=["python", "main.py"],
        directory=tmp_path,
    )
    package = legacy_package(spec)

    async def scenario():
        supervisor = PluginSupervisor()
        try:
            with pytest.raises(AppError) as excinfo:
                await supervisor.invoke_tool(package, package.tools[0], {})
            assert excinfo.value.code == ErrorCode.PLUGIN_ERROR
        finally:
            await supervisor.close()

    asyncio.run(scenario())

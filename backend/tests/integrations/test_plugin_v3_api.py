"""v3 插件包：工具组件注册与 executor 分派。"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.services.plugins.runtime import close_supervisor
from app.services.tooling.core import executor as tool_executor

SCHEMA = {
    "type": "object",
    "properties": {"text": {"type": "string"}},
    "additionalProperties": False,
}


def _write(directory: Path, files: dict[str, str]) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        target = directory / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return directory


def _write_package(root: Path) -> Path:
    manifest = {
        "apiVersion": "prism.plugin/v3",
        "id": "runtime_demo",
        "version": "0.1.0",
        "runtime": {"entrypoint": "main", "timeout_seconds": 30},
        "components": {"tools": ["tools/echo.yaml"]},
    }
    tool = {"id": "echo", "entry": "tools/echo.py", "class": "EchoTool", "input_schema": SCHEMA}
    return _write(
        root / "runtime_demo",
        {
            "manifest.yaml": yaml.safe_dump(manifest, sort_keys=False),
            "main.py": "from prism_plugin import Plugin\n\nif __name__ == '__main__':\n    Plugin().run()\n",
            "tools/echo.yaml": yaml.safe_dump(tool, sort_keys=False),
            "tools/echo.py": (
                "from prism_plugin import Tool\n\n\n"
                "class EchoTool(Tool):\n"
                "    def invoke(self, arguments, config, context):\n"
                "        return {'arguments': arguments, 'config': config}\n"
            ),
        },
    )


def _write_app_package(root: Path) -> Path:
    manifest = {
        "apiVersion": "prism.plugin/v3",
        "id": "visual_v3",
        "version": "0.1.0",
        "runtime": {"entrypoint": "main"},
        "components": {"apps": ["apps/dashboard.yaml"]},
    }
    app = {
        "id": "dashboard",
        "name": "Dashboard",
        "labels": {"zh": "仪表盘", "en": "Dashboard"},
        "entry": "ui/app/index.js",
        "permission": "read",
        "order": 10,
    }
    return _write(
        root / "visual_v3",
        {
            "manifest.yaml": yaml.safe_dump(manifest, sort_keys=False),
            "main.py": "from prism_plugin import Plugin\n",
            "apps/dashboard.yaml": yaml.safe_dump(app, sort_keys=False),
            "ui/app/index.js": "export default function App(){ return null }\n",
        },
    )


@pytest.fixture
def plugin_root(tmp_path, monkeypatch):
    root = tmp_path / "plugins"
    root.mkdir()
    monkeypatch.setattr(settings, "plugin_dir", str(root))
    return root


def test_register_v3_component(client, plugin_root):
    _write_package(plugin_root)

    response = client.post("/api/v1/tools/plugins/runtime_demo/components/echo/register")
    assert response.status_code == 201
    body = response.json()
    assert body["name"] == "runtime_demo.echo"
    assert body["execution_type"] == "plugin"
    assert body["config"] == {
        "plugin": "runtime_demo",
        "component": "echo",
        "version": "0.1.0",
    }
    assert body["permissions"] == []


def test_register_v3_component_twice_conflicts(client, plugin_root):
    _write_package(plugin_root)
    assert client.post("/api/v1/tools/plugins/runtime_demo/components/echo/register").status_code == 201
    assert client.post("/api/v1/tools/plugins/runtime_demo/components/echo/register").status_code == 409


def test_register_unknown_v3_component_returns_404(client, plugin_root):
    _write_package(plugin_root)
    assert client.post("/api/v1/tools/plugins/runtime_demo/components/nope/register").status_code == 404


def test_v3_component_appears_in_plugin_list(client, plugin_root):
    _write_package(plugin_root)

    entry = next(
        item for item in client.get("/api/v1/tools/plugins").json() if item["name"] == "runtime_demo.echo"
    )
    assert entry["package"] == "runtime_demo"
    assert entry["component"] == "echo"
    assert entry["kind"] == "tool"
    assert entry["installed"] is False

    assert client.post("/api/v1/tools/plugins/runtime_demo/components/echo/register").status_code == 201
    entry = next(
        item for item in client.get("/api/v1/tools/plugins").json() if item["name"] == "runtime_demo.echo"
    )
    assert entry["installed"] is True


def test_v3_app_is_listed_and_its_asset_served(client, plugin_root):
    _write_app_package(plugin_root)

    response = client.get("/api/v1/tools/plugins/apps")
    assert response.status_code == 200
    app = next(item for item in response.json() if item["plugin"] == "visual_v3")
    assert app["id"] == "dashboard"
    assert app["entry_url"] == "/tools/plugins/visual_v3/ui/app/index.js"

    asset = client.get("/api/v1" + app["entry_url"])
    assert asset.status_code == 200
    assert "export default function App" in asset.text


def test_execute_plugin_v3_tool(plugin_root):
    _write_package(plugin_root)
    tool = SimpleNamespace(
        name="runtime_demo.echo",
        config={"plugin": "runtime_demo", "component": "echo"},
        timeout_seconds=5,
        tenant_id="tenant_1",
    )

    async def scenario():
        try:
            return await tool_executor._execute_plugin(
                tool,
                {"text": "hi"},
                tool_config={"prefix": "x"},
                agent_id="agt_1",
            )
        finally:
            await close_supervisor()

    result = asyncio.run(scenario())
    assert result == {"arguments": {"text": "hi"}, "config": {"prefix": "x"}}


def test_execute_plugin_v3_rejects_isolated_directory(plugin_root):
    _write_package(plugin_root)
    tool = SimpleNamespace(
        name="runtime_demo.echo",
        config={"plugin": "runtime_demo", "component": "echo"},
        timeout_seconds=5,
        tenant_id="tenant_1",
    )

    async def scenario():
        try:
            with pytest.raises(AppError) as excinfo:
                await tool_executor._execute_plugin(tool, {"text": "hi"}, directory_restricted=True)
            assert excinfo.value.code == ErrorCode.POLICY_DENIED
        finally:
            await close_supervisor()

    asyncio.run(scenario())

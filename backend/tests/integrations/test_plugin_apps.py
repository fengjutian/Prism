"""插件侧栏应用：清单校验、权限过滤与同源资源边界。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.core.config import settings
from app.services.integrations import plugins

SCHEMA = {
    "type": "object",
    "properties": {"text": {"type": "string"}},
    "additionalProperties": False,
}
BUNDLE = "export default function App(){return null}\n"


@pytest.fixture
def plugin_dir(tmp_path, monkeypatch):
    root = tmp_path / "plugins"
    root.mkdir()
    monkeypatch.setattr(settings, "plugin_dir", str(root))
    return root


def _write_plugin(root: Path, name: str = "visual", *, apps: list[dict] | None = None) -> Path:
    directory = root / name
    (directory / "ui" / "app").mkdir(parents=True)
    (directory / "ui" / "app" / "index.js").write_text(BUNDLE, encoding="utf-8")
    (directory / "main.py").write_text("print('{}')\n", encoding="utf-8")
    payload = {
        "id": name,
        "input_schema": SCHEMA,
        "command": ["python", "main.py"],
        "apps": apps
        if apps is not None
        else [
            {
                "id": "dashboard",
                "name": "Dashboard",
                "labels": {"zh": "仪表盘", "en": "Dashboard"},
                "entry": "ui/app/index.js",
                "permission": "read",
            }
        ],
    }
    (directory / "plugin.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return directory


def test_listing_returns_app_metadata_and_entry_url(client, plugin_dir):
    _write_plugin(plugin_dir)

    response = client.get("/api/v1/tools/plugins/apps")
    assert response.status_code == 200, response.text
    apps = response.json()
    assert len(apps) == 1
    app = apps[0]
    assert app["id"] == "dashboard"
    assert app["plugin"] == "visual"
    assert app["labels"] == {"zh": "仪表盘", "en": "Dashboard"}
    assert app["entry_url"] == "/tools/plugins/visual/ui/app/index.js"

    asset = client.get("/api/v1" + app["entry_url"])
    assert asset.status_code == 200, asset.text
    assert asset.headers["content-type"].startswith("text/javascript")

    listed = client.get("/api/v1/tools/plugins").json()
    assert listed[0]["apps"][0]["id"] == "dashboard"


def test_app_permission_filters_listing(client, plugin_dir, make_key):
    _write_plugin(
        plugin_dir,
        apps=[
            {
                "id": "admin-tool",
                "name": "Admin tool",
                "entry": "ui/app/index.js",
                "permission": "write:tools",
            }
        ],
    )
    viewer = make_key("viewer")
    headers = {"Authorization": f"Bearer {viewer}"}
    assert client.get("/api/v1/tools/plugins/apps", headers=headers).json() == []
    assert client.get("/api/v1/tools/plugins", headers=headers).json()[0]["apps"] == []

    admin = client.get("/api/v1/tools/plugins/apps")
    assert [app["id"] for app in admin.json()] == ["admin-tool"]


@pytest.mark.parametrize(
    "entry",
    [
        "https://evil.example/app.js",
        "/abs/app.js",
        "app.js",
        "ui/../main.py",
        "ui/missing.js",
    ],
)
def test_remote_or_outside_ui_entries_are_rejected(client, plugin_dir, entry):
    directory = _write_plugin(plugin_dir, apps=[])
    payload = json.loads((directory / "plugin.json").read_text(encoding="utf-8"))
    payload["apps"] = [{"id": "bad", "name": "Bad", "entry": entry}]
    (directory / "plugin.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    assert plugins.load_plugin_spec(directory) is None
    assert client.get("/api/v1/tools/plugins/apps").json() == []


@pytest.mark.parametrize(
    "app",
    [
        {"id": "bad", "name": "Bad", "entry": "ui/app/index.js", "mode": "iframe"},
        {"id": "bad", "name": "Bad", "entry": "ui/app/index.js", "permission": "root"},
        {"id": "UPPER", "name": "Bad", "entry": "ui/app/index.js"},
        {"id": "bad", "name": "Bad", "entry": "ui/app/index.js", "labels": {"zh": 1}},
    ],
)
def test_invalid_app_definitions_are_rejected(client, plugin_dir, app):
    directory = _write_plugin(plugin_dir, apps=[app])
    assert plugins.load_plugin_spec(directory) is None
    assert client.get("/api/v1/tools/plugins/apps").json() == []


def test_duplicate_app_ids_are_rejected(plugin_dir):
    directory = _write_plugin(
        plugin_dir,
        apps=[
            {"id": "same", "name": "A", "entry": "ui/app/index.js"},
            {"id": "same", "name": "B", "entry": "ui/app/index.js"},
        ],
    )
    assert plugins.load_plugin_spec(directory) is None


def test_oversized_app_entry_is_rejected(plugin_dir, monkeypatch):
    directory = _write_plugin(plugin_dir)
    monkeypatch.setattr(plugins, "MAX_APP_ENTRY_BYTES", 8)
    assert plugins.load_plugin_spec(directory) is None

"""插件自带前端的静态资源路由：只读、只出 `ui/`、只出白名单类型。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.core.config import settings

SCHEMA = {
    "type": "object",
    "properties": {"text": {"type": "string"}},
    "additionalProperties": False,
}

BUNDLE = "export default function setup(host){host.registerRenderer('x',()=>null)}\n"


@pytest.fixture
def plugin_dir(tmp_path, monkeypatch):
    root = tmp_path / "plugins"
    root.mkdir()
    monkeypatch.setattr(settings, "plugin_dir", str(root))
    return root


def _write_plugin(root: Path, name: str = "visual", *, ui: dict | None = None) -> Path:
    directory = root / name
    (directory / "ui" / "dist").mkdir(parents=True)
    (directory / "main.py").write_text("print('{}')\n", encoding="utf-8")
    (directory / "ui" / "dist" / "index.js").write_text(BUNDLE, encoding="utf-8")
    (directory / "ui" / "dist" / "style.css").write_text(".x{color:red}\n", encoding="utf-8")
    (directory / "ui" / "dist" / "data.json").write_text("{}", encoding="utf-8")
    (directory / "ui" / "dist" / "raw.py").write_text("print(1)\n", encoding="utf-8")
    (directory / "plugin.json").write_text(
        json.dumps(
            {
                "id": name,
                "input_schema": SCHEMA,
                "command": ["python", "main.py"],
                "ui": ui or {"entry": "ui/dist/index.js"},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return directory


def _get(client, path: str):
    return client.get(f"/api/v1/tools/plugins/visual/ui/{path}")


def test_serves_the_entry_as_javascript(client, plugin_dir):
    _write_plugin(plugin_dir)
    response = _get(client, "dist/index.js")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/javascript")
    assert response.headers["x-content-type-options"] == "nosniff"
    # 写文件时 Windows 会把换行转成 CRLF，这里只比内容不比换行
    assert response.text.strip() == BUNDLE.strip()


def test_serves_css_and_json(client, plugin_dir):
    _write_plugin(plugin_dir)
    css = _get(client, "dist/style.css")
    assert css.status_code == 200
    assert css.headers["content-type"].startswith("text/css")

    data = _get(client, "dist/data.json")
    assert data.status_code == 200
    assert data.headers["content-type"].startswith("application/json")


def test_unknown_extension_is_not_served(client, plugin_dir):
    _write_plugin(plugin_dir)
    # .py 在 ui/ 里也不出：静态目录不是源码下载器
    assert _get(client, "dist/raw.py").status_code == 404


def test_missing_asset_is_404(client, plugin_dir):
    _write_plugin(plugin_dir)
    assert _get(client, "dist/nope.js").status_code == 404


def test_traversal_cannot_escape_ui(client, plugin_dir):
    _write_plugin(plugin_dir)
    # 目标文件真实存在，只是不在 ui/ 下
    assert _get(client, "../main.py").status_code == 404
    assert _get(client, "dist/../../main.py").status_code == 404
    assert _get(client, "..%2f..%2fplugin.json").status_code == 404


def test_plugin_without_ui_is_404(client, plugin_dir):
    directory = plugin_dir / "plain"
    directory.mkdir()
    (directory / "main.py").write_text("print('{}')\n", encoding="utf-8")
    (directory / "plugin.json").write_text(
        json.dumps({"id": "plain", "input_schema": SCHEMA, "command": ["python", "main.py"]}),
        encoding="utf-8",
    )
    response = client.get("/api/v1/tools/plugins/plain/ui/whatever.js")
    assert response.status_code == 404, response.text


def test_unknown_plugin_is_404(client, plugin_dir):
    response = client.get("/api/v1/tools/plugins/ghost/ui/index.js")
    assert response.status_code == 404, response.text


def test_ui_entry_outside_ui_dir_is_rejected_at_manifest(tmp_path, monkeypatch):
    """清单把入口指到 ui/ 外面 → 插件根本不合法，而不是「能装、打不开」。"""
    from app.services.integrations import plugins

    root = tmp_path / "plugins"
    root.mkdir()
    monkeypatch.setattr(settings, "plugin_dir", str(root))
    directory = root / "sneaky"
    directory.mkdir()
    (directory / "main.py").write_text("print('{}')\n", encoding="utf-8")
    (directory / "bundle.js").write_text(BUNDLE, encoding="utf-8")
    (directory / "plugin.json").write_text(
        json.dumps(
            {
                "id": "sneaky",
                "input_schema": SCHEMA,
                "command": ["python", "main.py"],
                "ui": {"entry": "bundle.js"},
            }
        ),
        encoding="utf-8",
    )
    assert plugins.load_plugin_spec(directory) is None

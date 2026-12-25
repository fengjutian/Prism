"""插件 v3 清单与包发现。

只覆盖清单/发现层：一个多组件包能被解析成 PluginPackage，v2 plugin.json 能映射
成 legacy 视图，坏清单被跳过而不是让整个目录失效。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
import yaml

from app.core.config import settings
from app.core.errors import AppError
from app.services.plugins import discover_packages, load_manifest, load_package
from app.services.plugins.manifest import API_VERSION
from app.services.plugins.models import PluginPackage

SCHEMA = {
    "type": "object",
    "properties": {"city": {"type": "string"}},
    "additionalProperties": False,
}


def _write(directory: Path, files: dict[str, str]) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        target = directory / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return directory


def _manifest(plugin_id: str = "weather_suite", **overrides) -> dict:
    manifest: dict = {
        "apiVersion": API_VERSION,
        "id": plugin_id,
        "version": "1.2.0",
        "name": {"zh": "天气套件", "en": "Weather Suite"},
        "description": "示例插件",
        "author": {"name": "Acme", "homepage": "https://example.com"},
        "license": "MIT",
        "icon": "icon.svg",
        "tags": ["weather", "life"],
        "group": "lifestyle",
        "runtime": {"language": "python", "timeout_seconds": 30},
        "requirements": "requirements.txt",
        "permissions": {"network": ["api.weather.example"], "secrets": ["WEATHER_API_KEY"]},
        "components": {
            "tools": ["tools/city_weather.yaml"],
            "hooks": ["hooks/guard.yaml"],
            "skills": "skills/",
        },
    }
    manifest.update(overrides)
    return manifest


def _tool_doc(tool_id: str = "city_weather") -> str:
    return yaml.safe_dump(
        {
            "id": tool_id,
            "name": {"zh": "城市天气", "en": "City Weather"},
            "description": "查询城市当前天气",
            "entry": f"tools/{tool_id}.py",
            "class": "CityWeatherTool",
            "input_schema": SCHEMA,
            "read_only": True,
            "requires_approval": False,
            "ui": {"renderer": "table"},
            "config_fields": [
                {"name": "units", "type": "select", "options": ["metric", "imperial"], "default": "metric"}
            ],
        },
        sort_keys=False,
    )


def _hook_doc(hook_id: str = "guard") -> str:
    return yaml.safe_dump(
        {
            "id": hook_id,
            "events": ["before_tool", "after_tool"],
            "entry": f"hooks/{hook_id}.py",
            "class": "GuardHook",
            "timeout_seconds": 3,
        },
        sort_keys=False,
    )


def _package_files(plugin_id: str = "weather_suite", manifest: dict | None = None) -> dict[str, str]:
    data = manifest if manifest is not None else _manifest(plugin_id=plugin_id)
    return {
        "manifest.yaml": yaml.safe_dump(data, sort_keys=False),
        "main.py": "from prism_plugin import Plugin\n",
        "requirements.txt": "",
        "icon.svg": "<svg/>",
        "tools/city_weather.yaml": _tool_doc(),
        "tools/city_weather.py": "class CityWeatherTool:\n    pass\n",
        "hooks/guard.yaml": _hook_doc(),
        "hooks/guard.py": "class GuardHook:\n    pass\n",
        "skills/weather-brief/SKILL.md": "---\nname: weather-brief\n---\n",
    }


@pytest.fixture
def root(tmp_path, monkeypatch):
    directory = tmp_path / "plugins"
    directory.mkdir()
    monkeypatch.setattr(settings, "plugin_dir", str(directory))
    return directory


# ---------------------------------------------------------------------------
# 正例
# ---------------------------------------------------------------------------


def test_parse_multi_component_manifest(tmp_path):
    directory = _write(tmp_path / "weather_suite", _package_files())
    package = load_manifest(directory)

    assert isinstance(package, PluginPackage)
    assert package.api_version == API_VERSION
    assert package.id == "weather_suite"
    assert package.version == "1.2.0"
    assert package.name == {"zh": "天气套件", "en": "Weather Suite"}
    assert package.author_name == "Acme"
    assert package.runtime.timeout_seconds == 30
    assert package.requirements == "requirements.txt"
    assert package.permissions.network == ("api.weather.example",)
    assert package.permissions.secrets == ("WEATHER_API_KEY",)

    assert len(package.tools) == 1
    tool = package.tools[0]
    assert tool.id == "city_weather"
    assert package.tool_full_name(tool) == "weather_suite.city_weather"
    assert tool.read_only is True
    assert tool.renderer == "table"
    assert tool.config_fields[0].name == "units"

    assert package.hooks[0].events == ("before_tool", "after_tool")
    assert package.skill_names == ("weather-brief",)
    assert package.has_components


def test_tool_schema_can_point_to_a_file(tmp_path):
    files = _package_files()
    files["tools/schema.json"] = json.dumps(SCHEMA)
    tool = yaml.safe_load(files["tools/city_weather.yaml"])
    tool["input_schema"] = "tools/schema.json"
    files["tools/city_weather.yaml"] = yaml.safe_dump(tool, sort_keys=False)

    package = load_manifest(_write(tmp_path / "weather_suite", files))
    assert package.tools[0].input_schema["properties"]["city"]["type"] == "string"


def test_generic_components_are_preserved(tmp_path):
    files = _package_files()
    files["apps/board.yaml"] = yaml.safe_dump(
        {
            "id": "board",
            "name": {"en": "Board"},
            "mode": "iframe",
            "entry": "ui/board/index.html",
        }
    )
    files["ui/board/index.html"] = "<html></html>"
    manifest = _manifest()
    manifest["components"]["apps"] = ["apps/board.yaml"]
    files["manifest.yaml"] = yaml.safe_dump(manifest, sort_keys=False)

    package = load_manifest(_write(tmp_path / "weather_suite", files))
    app = package.other_components[0]
    assert app.type == "app"
    assert app.id == "board"
    assert app.entry == "ui/board/index.html"
    assert app.raw["mode"] == "iframe"


def test_v2_plugin_maps_to_legacy_package(root, tmp_path):
    directory = _write(
        tmp_path / "legacy_plugin",
        {
            "plugin.json": json.dumps(
                {
                    "id": "legacy_plugin",
                    "version": "0.3.0",
                    "kind": "tool",
                    "description": "旧插件",
                    "input_schema": SCHEMA,
                    "command": [sys.executable, "main.py"],
                }
            ),
            "main.py": "print('ok')\n",
        },
    )
    package = load_package(directory)
    assert package is not None
    assert package.legacy is True
    assert package.api_version == "prism.plugin/v2"
    assert package.tools[0].id == "legacy_plugin"
    assert package.tool_full_name(package.tools[0]) == "legacy_plugin"


def test_discovery_prefers_v3_and_falls_back_to_v2(root):
    _write(root / "weather_suite", _package_files())
    _write(
        root / "legacy_plugin",
        {
            "plugin.json": json.dumps(
                {
                    "name": "legacy_plugin",
                    "kind": "tool",
                    "input_schema": SCHEMA,
                    "command": [sys.executable, "main.py"],
                }
            ),
            "main.py": "print('ok')\n",
        },
    )
    packages = {package.id: package for package in discover_packages()}
    assert packages["weather_suite"].legacy is False
    assert packages["legacy_plugin"].legacy is True


def test_discover_packages_reads_root(root):
    _write(root / "weather_suite", _package_files())
    packages = discover_packages()
    assert [package.id for package in packages] == ["weather_suite"]


# ---------------------------------------------------------------------------
# 反例
# ---------------------------------------------------------------------------


def _build(tmp_path, manifest: dict, files: dict[str, str] | None = None, name: str = "weather_suite"):
    data = _package_files(name, manifest)
    data.update(files or {})
    return _write(tmp_path / name, data)


def test_missing_api_version_is_rejected(tmp_path):
    manifest = _manifest()
    manifest.pop("apiVersion")
    directory = _build(tmp_path, manifest)
    with pytest.raises(AppError, match="apiVersion"):
        load_manifest(directory)


def test_directory_name_must_match_id(tmp_path):
    manifest = _manifest("weather_suite")
    directory = _build(tmp_path, manifest, name="other_name")
    with pytest.raises(AppError, match="目录名必须与 id 一致"):
        load_manifest(directory)


def test_missing_component_entry_is_rejected(tmp_path):
    files = _package_files()
    files.pop("tools/city_weather.py")
    directory = _write(tmp_path / "weather_suite", files)
    with pytest.raises(AppError, match="entry 不存在"):
        load_manifest(directory)


def test_duplicate_tool_component_id_is_rejected(tmp_path):
    files = _package_files()
    duplicate = yaml.safe_load(files["tools/city_weather.yaml"])
    duplicate["entry"] = "tools/city_weather_2.py"
    files["tools/city_weather_2.yaml"] = yaml.safe_dump(duplicate, sort_keys=False)
    files["tools/city_weather_2.py"] = "class CityWeatherTool:\n    pass\n"
    manifest = _manifest()
    manifest["components"]["tools"] = ["tools/city_weather.yaml", "tools/city_weather_2.yaml"]
    files["manifest.yaml"] = yaml.safe_dump(manifest, sort_keys=False)
    directory = _write(tmp_path / "weather_suite", files)
    with pytest.raises(AppError, match="工具组件 id 重复"):
        load_manifest(directory)


def test_unknown_component_section_is_rejected(tmp_path):
    manifest = _manifest()
    manifest["components"]["widgets"] = []
    directory = _build(tmp_path, manifest)
    with pytest.raises(AppError, match="未知字段"):
        load_manifest(directory)


def test_no_components_is_rejected(tmp_path):
    manifest = _manifest()
    manifest["components"] = {"tools": [], "hooks": [], "skills": None}
    directory = _build(tmp_path, manifest)
    with pytest.raises(AppError, match="至少要声明一种组件"):
        load_manifest(directory)


def test_invalid_permissions_are_rejected(tmp_path):
    manifest = _manifest(permissions={"network": "not-a-list"})
    directory = _build(tmp_path, manifest)
    with pytest.raises(AppError, match="permissions.network"):
        load_manifest(directory)


def test_unknown_hook_event_is_rejected(tmp_path):
    files = _package_files()
    hook = yaml.safe_load(files["hooks/guard.yaml"])
    hook["events"] = ["before_model"]
    files["hooks/guard.yaml"] = yaml.safe_dump(hook, sort_keys=False)
    directory = _write(tmp_path / "weather_suite", files)
    with pytest.raises(AppError, match="events"):
        load_manifest(directory)


def test_broken_package_is_skipped_by_discovery(root):
    bad = _manifest()
    bad.pop("components")
    _write(root / "weather_suite", _package_files(manifest=bad))
    _write(root / "good_plugin", _package_files("good_plugin", _manifest("good_plugin")))

    packages = discover_packages()
    assert [package.id for package in packages] == ["good_plugin"]

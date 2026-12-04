"""清单 v2：kind / version / config_fields / ui.entry 的校验。

这些用例只走服务层（`load_plugin_spec` / `discover_plugins`），不碰 HTTP——
清单校验是「装得进来」的第一道门，坏了插件应该被**跳过**而不是让整个目录失效。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from app.core.config import settings
from app.services.integrations import plugins

SCHEMA = {
    "type": "object",
    "properties": {"text": {"type": "string"}},
    "additionalProperties": False,
}


def _write(directory: Path, manifest: dict, files: dict[str, str] | None = None) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    if "command" not in manifest and manifest.get("kind", "tool") == "tool":
        manifest = {**manifest, "command": [sys.executable, "main.py"]}
    (directory / "plugin.json").write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8"
    )
    for name, content in (files or {"main.py": "pass\n"}).items():
        target = directory / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return directory


@pytest.fixture
def root(tmp_path, monkeypatch):
    directory = tmp_path / "plugins"
    directory.mkdir()
    monkeypatch.setattr(settings, "plugin_dir", str(directory))
    return directory


# ---------------------------------------------------------------------------
# 版本
# ---------------------------------------------------------------------------


def test_version_compare_is_numeric_not_textual():
    # 字符串比较会把 1.10.0 判成比 1.9.0 旧——这正是版本比较最容易错的地方
    assert plugins.compare_versions("1.10.0", "1.9.0") == 1
    assert plugins.compare_versions("1.9.0", "1.10.0") == -1
    assert plugins.compare_versions("1.0.0", "1.0.0") == 0
    assert plugins.is_newer("2.0.0", "1.99.99") is True


def test_missing_version_falls_back_to_zero(root):
    directory = _write(root / "no_version", {"name": "no_version", "input_schema": SCHEMA})
    spec = plugins.load_plugin_spec(directory)
    assert spec is not None
    assert spec.version == plugins.DEFAULT_VERSION


@pytest.mark.parametrize("bad", ["1.0", "v1.0.0", "1.0.0-beta", "1.0.0.0"])
def test_invalid_version_rejects_plugin(root, bad):
    directory = _write(
        root / "bad_version",
        {"name": "bad_version", "input_schema": SCHEMA, "version": bad},
    )
    assert plugins.load_plugin_spec(directory) is None


# ---------------------------------------------------------------------------
# id / name 兼容
# ---------------------------------------------------------------------------


def test_id_is_accepted_as_name_alias(root):
    directory = _write(root / "aliased", {"id": "aliased", "input_schema": SCHEMA})
    spec = plugins.load_plugin_spec(directory)
    assert spec is not None and spec.name == "aliased"


def test_id_and_name_mismatch_rejects_plugin(root):
    directory = _write(
        root / "clash",
        {"id": "clash", "name": "other", "input_schema": SCHEMA},
    )
    assert plugins.load_plugin_spec(directory) is None


# ---------------------------------------------------------------------------
# kind
# ---------------------------------------------------------------------------


def test_kind_defaults_to_tool(root):
    directory = _write(root / "plain", {"name": "plain", "input_schema": SCHEMA})
    spec = plugins.load_plugin_spec(directory)
    assert spec is not None and spec.kind == "tool"


def test_unknown_kind_rejects_plugin(root):
    directory = _write(
        root / "weird", {"name": "weird", "kind": "middleware", "input_schema": SCHEMA}
    )
    assert plugins.load_plugin_spec(directory) is None


def test_skill_plugin_lists_its_skills(root):
    directory = _write(
        root / "skilled",
        {"name": "skilled", "kind": "skill"},
        {
            "skills/alpha/SKILL.md": "---\nname: alpha\n---\n做甲事\n",
            "skills/beta/SKILL.md": "---\nname: beta\n---\n做乙事\n",
        },
    )
    spec = plugins.load_plugin_spec(directory)
    assert spec is not None
    assert spec.kind == "skill"
    assert spec.skill_names == ("alpha", "beta")
    # 技能插件不执行 command
    assert spec.command == []


def test_skill_plugin_without_skills_dir_rejects(root):
    directory = _write(root / "empty_skill", {"name": "empty_skill", "kind": "skill"})
    assert plugins.load_plugin_spec(directory) is None


def test_hook_plugin_requires_entry_file(root):
    without_entry = _write(root / "hookless", {"name": "hookless", "kind": "hook"})
    assert plugins.load_plugin_spec(without_entry) is None

    with_entry = _write(
        root / "hooked",
        {"name": "hooked", "kind": "hook", "entry": "hook.py"},
        {"hook.py": "def handle(event):\n    return {}\n"},
    )
    spec = plugins.load_plugin_spec(with_entry)
    assert spec is not None and spec.entry == "hook.py"


# ---------------------------------------------------------------------------
# config_fields
# ---------------------------------------------------------------------------


def test_config_fields_are_validated_and_defaulted(root):
    directory = _write(
        root / "configured",
        {
            "name": "configured",
            "input_schema": SCHEMA,
            "config_fields": [
                {"name": "prefix", "type": "text", "label": "前缀", "default": "你好"},
                {"name": "style", "type": "select", "options": ["a", "b"], "default": "a"},
                {"name": "flag", "type": "boolean", "default": True},
            ],
        },
    )
    spec = plugins.load_plugin_spec(directory)
    assert spec is not None
    assert spec.default_config() == {"prefix": "你好", "style": "a", "flag": True}


@pytest.mark.parametrize(
    "fields",
    [
        [{"name": "Bad Name"}],
        [{"name": "dup"}, {"name": "dup"}],
        [{"name": "x", "type": "json"}],
        [{"name": "x", "type": "select"}],
        [{"name": "x", "type": "select", "options": ["a"], "default": "b"}],
        [{"name": "x", "type": "number", "default": "1"}],
        [{"name": "x", "max_length": 0}],
    ],
)
def test_invalid_config_fields_reject_plugin(root, fields):
    directory = _write(
        root / "bad_config",
        {"name": "bad_config", "input_schema": SCHEMA, "config_fields": fields},
    )
    assert plugins.load_plugin_spec(directory) is None


# ---------------------------------------------------------------------------
# ui.entry
# ---------------------------------------------------------------------------


def test_ui_entry_must_exist(root):
    directory = _write(
        root / "ghost_ui",
        {"name": "ghost_ui", "input_schema": SCHEMA, "ui": {"entry": "ui/dist/index.js"}},
    )
    assert plugins.load_plugin_spec(directory) is None


def test_ui_entry_cannot_escape_plugin_dir(root):
    outside = root / "secret.js"
    outside.write_text("x", encoding="utf-8")
    directory = _write(
        root / "escaping",
        {"name": "escaping", "input_schema": SCHEMA, "ui": {"entry": "../secret.js"}},
    )
    assert plugins.load_plugin_spec(directory) is None


def test_ui_entry_is_accepted_when_present(root):
    directory = _write(
        root / "with_ui",
        {
            "name": "with_ui",
            "input_schema": SCHEMA,
            "ui": {"entry": "ui/dist/index.js"},
        },
        {"main.py": "pass\n", "ui/dist/index.js": "export default {}"},
    )
    spec = plugins.load_plugin_spec(directory)
    assert spec is not None
    assert spec.ui_entry == "ui/dist/index.js"

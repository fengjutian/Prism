"""kind=skill 插件：把插件里的技能导进租户技能库。

守两件事：

1. 技能是**租户内容**——平台超管装了插件不等于所有租户都有了这个技能；
2. 导入不覆盖别人的同名技能，只覆盖同一个插件上次导入的那份。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from app.core.config import settings

SCHEMA = {
    "type": "object",
    "properties": {"text": {"type": "string"}},
    "additionalProperties": False,
}

SKILL_MD = "---\nname: {name}\ndescription: {desc}\n---\n{body}\n"


@pytest.fixture
def plugin_dir(tmp_path, monkeypatch):
    root = tmp_path / "plugins"
    root.mkdir()
    monkeypatch.setattr(settings, "plugin_dir", str(root))
    return root


def _write_skill_plugin(root: Path, name: str = "skiller") -> Path:
    directory = root / name
    directory.mkdir(parents=True)
    (directory / "plugin.json").write_text(
        json.dumps({"id": name, "kind": "skill", "version": "1.0.0"}, ensure_ascii=False),
        encoding="utf-8",
    )
    for skill, desc in (("alpha", "甲技能"), ("beta", "乙技能")):
        skill_dir = directory / "skills" / skill
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(
            SKILL_MD.format(name=skill, desc=desc, body=f"{skill} 的做法"), encoding="utf-8"
        )
    return directory


def _write_v3_skill_plugin(root: Path, name: str = "skiller_v3") -> Path:
    directory = root / name
    directory.mkdir(parents=True)
    manifest = {
        "apiVersion": "prism.plugin/v3",
        "id": name,
        "version": "1.0.0",
        "runtime": {"entrypoint": "main"},
        "components": {"skills": "skills/"},
    }
    (directory / "manifest.yaml").write_text(yaml.safe_dump(manifest, sort_keys=False), encoding="utf-8")
    (directory / "main.py").write_text("from prism_plugin import Plugin\n", encoding="utf-8")
    for skill, desc in (("gamma", "丙技能"), ("delta", "丁技能")):
        skill_dir = directory / "skills" / skill
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(
            SKILL_MD.format(name=skill, desc=desc, body=f"{skill} 的做法"), encoding="utf-8"
        )
    return directory


def _import(client, name: str = "skiller"):
    return client.post(f"/api/v1/tools/plugins/{name}/skills/import")


def test_import_creates_disabled_skills(client, plugin_dir):
    _write_skill_plugin(plugin_dir)
    response = _import(client)
    assert response.status_code == 201, response.text
    assert sorted(response.json()["imported"]) == ["alpha", "beta"]

    skills = {item["name"]: item for item in client.get("/api/v1/skills").json()["items"]}
    assert set(skills) == {"alpha", "beta"}
    # 技能会进 system prompt，没人读过内容前不该默认生效
    assert skills["alpha"]["enabled"] is False
    assert skills["alpha"]["package_source"] == "plugin:skiller"


def test_import_v3_plugin_skills(client, plugin_dir):
    _write_v3_skill_plugin(plugin_dir)
    response = _import(client, "skiller_v3")
    assert response.status_code == 201, response.text
    assert sorted(response.json()["imported"]) == ["delta", "gamma"]

    skills = {item["name"]: item for item in client.get("/api/v1/skills").json()["items"]}
    assert skills["gamma"]["package_source"] == "plugin:skiller_v3"
    assert skills["gamma"]["enabled"] is False


def test_reimport_updates_the_same_plugin_skills(client, plugin_dir):
    directory = _write_skill_plugin(plugin_dir)
    _import(client)
    (directory / "skills" / "alpha" / "SKILL.md").write_text(
        SKILL_MD.format(name="alpha", desc="甲技能 v2", body="新的做法"), encoding="utf-8"
    )
    assert _import(client).status_code == 201

    skills = {item["name"]: item for item in client.get("/api/v1/skills").json()["items"]}
    assert skills["alpha"]["description"] == "甲技能 v2"
    assert "新的做法" in skills["alpha"]["instructions"]


def test_import_refuses_to_overwrite_foreign_skill(client, plugin_dir):
    _write_skill_plugin(plugin_dir)
    created = client.post(
        "/api/v1/skills",
        json={"name": "alpha", "description": "手工技能", "instructions": "手写"},
    )
    assert created.status_code in (201, 200), created.text

    response = _import(client)
    assert response.status_code == 409, response.text
    skills = {item["name"]: item for item in client.get("/api/v1/skills").json()["items"]}
    assert skills["alpha"]["description"] == "手工技能"


def test_import_rejects_tool_plugin(client, plugin_dir):
    directory = plugin_dir / "toolish"
    directory.mkdir()
    (directory / "plugin.json").write_text(
        json.dumps(
            {
                "id": "toolish",
                "input_schema": SCHEMA,
                "command": ["python", "main.py"],
            }
        ),
        encoding="utf-8",
    )
    (directory / "main.py").write_text("pass\n", encoding="utf-8")

    response = _import(client, "toolish")
    assert response.status_code == 422, response.text


def test_register_rejects_skill_plugin(client, plugin_dir):
    _write_skill_plugin(plugin_dir)
    response = client.post("/api/v1/tools/plugins/skiller/register")
    assert response.status_code == 422, response.text
    assert client.get("/api/v1/tools").json()["total"] == 0

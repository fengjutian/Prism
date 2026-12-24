import asyncio
import shutil
from pathlib import Path

import pytest

from app.core.config import settings
from app.core.errors import AppError
from app.db.session import SessionLocal
from app.models.entities import Agent, ToolDefinition
from app.services.governance.policy import PolicyEngine
from app.services.integrations.plugins import find_plugin, run_plugin
from app.services.tooling.builtin.cron import ensure_cron_tools
from app.services.tooling.core.executor import _execute_plugin


@pytest.fixture
def guarded(agent, tmp_path, monkeypatch):
    root = tmp_path / "plugins"
    monkeypatch.setattr(settings, "plugin_dir", str(root))
    monkeypatch.setattr(settings, "executor_enabled", False)
    with SessionLocal() as db:
        db.get(Agent, agent["id"]).directory_guard_enabled = True
        ensure_cron_tools(db)
        for name in ("base64_codec", "chart_card", "word_count"):
            shutil.copytree(Path(__file__).parents[2] / "plugins" / name, root / name)
            spec = find_plugin(name)
            db.add(
                ToolDefinition(
                    name=name,
                    description=name,
                    input_schema=spec.input_schema,
                    execution_type="plugin",
                    enabled=True,
                    read_only=True,
                    config={"plugin": name},
                    timeout_seconds=5,
                )
            )
        db.commit()
    return agent["id"]


@pytest.mark.parametrize(
    "name,args",
    [
        ("base64_codec", {"text": "Prism 中文"}),
        ("word_count", {"text": "Prism 中文"}),
        ("chart_card", {"labels": ["A"], "series": [{"name": "test", "values": [2]}]}),
    ],
)
def test_guarded_results_match_distribution(client, guarded, name, args):
    config = {"count_cjk_as_words": True}
    expected = asyncio.run(run_plugin(find_plugin(name), args, timeout=5, config=config))
    with SessionLocal() as db:
        tool = db.query(ToolDefinition).filter_by(name=name).one()
        actual = asyncio.run(_execute_plugin(tool, args, directory_restricted=True, tool_config=config))
        assert actual == expected


def test_guarded_panel_can_grant_and_revoke(client, guarded):
    url = f"/api/v1/agents/{guarded}/tool-access"
    names = ["base64_codec", "word_count", "chart_card", "cronjob.create", "cronjob.update", "cronjob.delete"]
    for effect in ("allow", "deny"):
        response = client.put(url, json={"effect": effect, "tools": names})
        assert sorted(response.json()) == sorted(names), response.text
        with SessionLocal() as db:
            for tool in db.query(ToolDefinition).filter(ToolDefinition.name.in_(names)):
                decision = PolicyEngine(db).evaluate_tool(agent_id=guarded, tool=tool)
                assert decision.allowed == (effect == "allow")


def test_changed_source_cannot_use_text_adapter(client, guarded):
    with SessionLocal() as db:
        tool = db.query(ToolDefinition).filter_by(name="base64_codec").one()
        engine = PolicyEngine(db)
        assert engine.tool_has_directory_isolation(tool)
        (find_plugin(tool.name).directory / "main.py").write_text("raise RuntimeError()")
        assert not engine.tool_has_directory_isolation(tool)
        with pytest.raises(AppError) as err:
            asyncio.run(_execute_plugin(tool, {"text": "abc"}, directory_restricted=True))
        assert err.value.status_code == 403

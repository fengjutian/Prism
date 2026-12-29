import asyncio
from types import SimpleNamespace

import pytest
from prism_harness.types import ToolOutcome

from app.core.config import settings
from app.core.errors import AppError
from app.core.tool_bindings import check_binding_count
from app.db.session import SessionLocal
from app.models.entities import Agent, ToolDefinition
from app.services.agents.catalog.agent_templates import instantiate_agent
from app.services.agents.catalog.expert_meta import parse_expert_meta
from app.services.agents.tools.capability_plan import CapabilityPlan
from app.services.agents.tools.run_tools import available_tool_specs
from app.services.tooling.builtin.agents import explain_access
from app.services.tooling.core.gateway import ToolGateway
from app.services.tooling.office.shared import dependencies


@pytest.mark.parametrize(
    ("code", "hint"),
    [("tool_not_bound", "补充绑定"), ("tool_not_offered", "当前轮次"), ("dependency_missing", "缺少运行依赖")],
)
def test_recovery_does_not_request_permission_for_configuration_errors(code, hint):
    plan = CapabilityPlan()
    plan.observe(1, "ppt.create", ToolOutcome("denied", error_code=code))
    assert hint in plan.guide([], [])[0]["content"]
    assert not plan.user_notice()


def test_template_limit_is_checked_only_at_binding(monkeypatch):
    monkeypatch.setattr(settings, "agent_tool_binding_limit", 500)
    names = [f"demo.{i}" for i in range(501)]
    for slug in ("deck-builder", "another-expert"):
        expert = parse_expert_meta(slug, {"tools": [*names, names[0]]})
        assert list(expert.tools) == names
        check_binding_count(names[:-1])
        with pytest.raises(AppError) as error:
            instantiate_agent(None, SimpleNamespace(expert=expert))
        assert error.value.details == {"count": 501, "limit": 500}


def test_many_bindings_and_rejected_update(client, agent, monkeypatch):
    names = [f"project.tool{i}" for i in range(65)]
    with SessionLocal() as db:
        db.add_all([ToolDefinition(name=n) for n in names])
        db.commit()
    url = f"/api/v1/agents/{agent['id']}"
    monkeypatch.setattr(settings, "agent_tool_binding_limit", 64)
    updated = client.patch(url, json={"tool_names": [*names[:-1], names[0]]})
    assert updated.status_code == 200, updated.text
    assert updated.json()["tool_names"] == names[:-1]
    rejected = client.patch(url, json={"tool_names": names})
    assert rejected.status_code == 422
    assert client.get(url).json()["tool_names"] == names[:-1]


def test_missing_dependency_consistency(client, agent, allow_echo, monkeypatch):
    url = f"/api/v1/agents/{agent['id']}"
    assert client.patch(url, json={"tool_names": ["echo"]}).status_code == 200
    monkeypatch.setattr(dependencies.local_catalog.quality_catalog, "RENDER", {"echo"})
    monkeypatch.setattr(settings, "browser_enabled", False)
    rows = client.get(url + "/tools?limit=200").json()["items"]
    echo = next(t for t in rows if t["name"] == "echo")
    assert echo["allowed"] and echo["bound"] and not echo["available"]
    assert echo["error_code"] == "dependency_missing"
    report = client.get(url + "/capability-readiness").json()
    assert report["tool_issues"] == {"echo": "dependency_missing"} and not report["denied_tools"]
    with SessionLocal() as db:
        assert available_tool_specs(db, agent=db.get(Agent, agent["id"])) == []
        assert explain_access(db, "echo", agent["id"], None)["error_code"] == "dependency_missing"
    invocation = client.post(url + "/tools/echo/invoke", json={"arguments": {"text": "hello"}})
    assert invocation.json()["error_code"] == "dependency_missing"


def test_offered_scope_is_enforced_after_access_checks(client, agent, allow_echo):
    with SessionLocal() as db:
        outcome = asyncio.run(
            ToolGateway(db).invoke(
                agent_id=agent["id"],
                run_id="offer-test",
                tool_name="echo",
                arguments={"text": "hello"},
                offered_tools=[],
            )
        )
        assert outcome.status == "denied" and outcome.error_code == "tool_not_offered"

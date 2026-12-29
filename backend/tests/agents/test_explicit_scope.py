import pytest

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.entities import Agent
from app.services.agents.runtime.requirements import check_task_requirements
from app.services.agents.tools.run_tools import available_tool_specs


def test_tool_access_and_scope_contract(client, agent, echo_tool):
    url = f"/api/v1/agents/{agent['id']}"
    request = {"tools": ["echo"], "effect": "allow"}
    assert client.patch(url, json={"tool_scope": "allowlist"}).status_code == 200
    assert client.put(url + "/tool-access", json={**request, "bind": False}).status_code == 200

    def status():
        rows = client.get(url + "/tools?limit=200").json()["items"]
        return next(row for row in rows if row["name"] == "echo")

    assert status()["allowed"] and not status()["available"]
    assert status()["blocking_reasons"] == ["unbound"]
    assert client.put(url + "/tool-access", json=request).json() == ["echo"]
    assert status()["available"] and status()["bound"]
    assert client.put(url + "/tool-access", json=request).json() == []
    assert client.put(url + "/tool-access", json={**request, "effect": "deny"}).status_code == 200
    assert status()["bound"] and not status()["allowed"]
    assert client.patch(url, json={"tool_names": []}).json()["tool_scope"] == "allowlist"
    assert not status()["bound"]
    assert client.patch(url, json={"tool_scope": "none"}).status_code == 200
    assert client.put(url + "/tool-access", json=request).status_code == 200
    assert status()["blocking_reasons"] == ["scope_disabled"]
    with SessionLocal() as db:
        assert available_tool_specs(db, agent=db.get(Agent, agent["id"])) == []
    assert client.patch(url, json={"tool_scope": "all_allowed"}).status_code == 200
    assert status()["available"]


def test_binding_limit_rolls_back_rule(client, agent, echo_tool, monkeypatch):
    monkeypatch.setattr(settings, "agent_tool_binding_limit", 50)
    url = f"/api/v1/agents/{agent['id']}"
    with SessionLocal() as db:
        item = db.get(Agent, agent["id"])
        item.tool_names = [f"old.{i}" for i in range(50)]
        item.tool_scope = "allowlist"
        db.commit()
    response = client.put(url + "/tool-access", json={"tools": ["echo"], "effect": "allow"})
    assert response.status_code == 422
    rows = client.get(url + "/tools?limit=200").json()["items"]
    assert not next(row for row in rows if row["name"] == "echo")["allowed"]


def test_all_allowed_grant_does_not_narrow_scope(client, agent, echo_tool):
    url = f"/api/v1/agents/{agent['id']}"
    assert client.put(url + "/tool-access", json={"tools": ["echo"], "effect": "allow"}).status_code == 200
    updated = client.get(url).json()
    assert updated["tool_scope"] == "all_allowed" and updated["tool_names"] == []


def test_template_baseline_and_stale_sync(client):
    uri = "/api/v1/agent-templates/deck-builder"
    template = client.get(uri).json()
    agent = client.post(uri + "/instantiate", json={"locale": "zh"}).json()["agent"]
    assert agent["template_state"]["version"] == template["version"]
    url = f"/api/v1/agents/{agent['id']}"
    sync = {"slug": "deck-builder", "locale": "zh", "version": "old"}
    assert client.patch(url, json={"template_sync": sync, "system_prompt": "lost"}).status_code == 409
    assert client.get(url).json()["system_prompt"] == agent["system_prompt"]
    sync["version"] = template["version"]
    response = client.patch(url, json={"template_sync": sync, "system_prompt": "custom"})
    assert response.status_code == 200
    assert response.json()["template_state"]["baseline"]["system_prompt"] == template["content"]
    assert response.json()["system_prompt"] == "custom"


@pytest.mark.parametrize("name", ["PPT", "Word", "Excel"])
def test_office_alternative(name):
    check_task_requirements(f"请生成 {name} 文件", {"office.exec"})


def test_repair_only_cannot_regrant_revoked_access(client, agent, echo_tool):
    url = f"/api/v1/agents/{agent['id']}"
    request = {"tools": ["echo"], "effect": "allow", "bind_only": True}
    assert client.patch(url, json={"tool_scope": "allowlist"}).status_code == 200
    assert client.put(url + "/tool-access", json=request).json() == []
    assert client.get(url).json()["tool_names"] == []
    assert (
        client.put(url + "/tool-access", json={"tools": ["echo"], "effect": "allow", "bind": False}).status_code
        == 200
    )
    assert client.put(url + "/tool-access", json=request).json() == ["echo"]
    assert client.get(url).json()["tool_names"] == ["echo"]

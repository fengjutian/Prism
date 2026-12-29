import pytest

from app.db.session import SessionLocal
from app.models.entities import Agent
from app.services.agents.catalog import tool_sync
from app.services.agents.catalog.expert_meta import parse_expert_meta


def test_template_packages():
    expert = parse_expert_meta("sample", {"tool_packages": ["office.ppt"], "tools": ["ppt.create"]})
    assert "ppt.create_deck" in expert.tools
    assert expert.tools.count("ppt.create") == 1


def test_package_diff_sync_and_stale(client, agent, echo_tool, monkeypatch):
    groups = {"sample": ["echo", "external.tool"]}
    monkeypatch.setattr(tool_sync, "PACKAGES", groups)
    url = "/api/v1/agents/" + agent["id"]
    client.patch(url, json={"tool_scope": "allowlist", "system_prompt": "custom"})
    request = {"packages": ["sample"], "mode": "review", "excluded": ["external.tool"]}
    plan = client.post(url + "/capability-plan", json=request).json()
    assert plan["next"] == ["echo"]
    payload = {"tool_sync": {**request, "revision": plan["revision"]}}
    groups["sample"].append("echo.two")
    assert client.patch(url, json=payload).status_code == 409
    assert client.get(url).json()["tool_names"] == []
    groups["sample"].pop()
    saved = client.patch(url, json=payload)
    assert saved.status_code == 200, saved.text
    assert saved.json()["tool_names"] == ["echo"] and saved.json()["system_prompt"] == "custom"
    assert client.get(url + "/capability-readiness").json()["denied_tools"] == ["echo"]
    assert client.patch(url, json=payload).status_code == 409
    assert client.patch(url, json={"tool_names": []}).status_code == 200
    plan = client.post(url + "/capability-plan", json={}).json()
    assert plan["next"] == [] and "echo" in plan["record"]["excluded"]


@pytest.mark.parametrize("mode", ["pinned", "auto", "review"])
def test_sync_modes(client, agent, echo_tool, monkeypatch, mode):
    groups = {"sample": ["member.a", "member.b"]}
    monkeypatch.setattr(tool_sync, "PACKAGES", groups)
    url = "/api/v1/agents/" + agent["id"]
    assert client.patch(url, json={"tool_names": ["echo"]}).status_code == 200

    def save(request):
        plan = client.post(url + "/capability-plan", json=request).json()
        response = client.patch(url, json={"tool_sync": {**request, "revision": plan["revision"]}})
        assert response.status_code == 200, response.text

    save({"packages": ["sample"], "mode": "review", "excluded": ["member.b"]})
    save({"mode": mode})
    groups["sample"] = ["member.b", "member.c"]
    with SessionLocal() as db:
        row = db.get(Agent, agent["id"])
        tool_sync.refresh_automatic(db, row)
        db.commit()
    expected = ["echo", "member.c"] if mode == "auto" else ["echo", "member.a"]
    assert client.get(url).json()["tool_names"] == expected
    plan = client.post(url + "/capability-plan", json={}).json()
    assert plan["next"] == (["echo", "member.a"] if mode == "pinned" else ["echo", "member.c"])
    assert plan["record"]["excluded"] == ["member.b"]


def test_missing_package_cannot_remove_existing_bindings(client, agent, echo_tool):
    url = "/api/v1/agents/" + agent["id"]
    client.patch(url, json={"tool_names": ["echo"]})
    request = {"packages": ["catalog:missing"]}
    plan = client.post(url + "/capability-plan", json=request).json()
    assert plan["invalid"]
    response = client.patch(url, json={"tool_sync": {**request, "revision": plan["revision"]}})
    assert response.status_code == 422 and client.get(url).json()["tool_names"] == ["echo"]

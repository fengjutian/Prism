from app.core.config import settings


def test_tool_catalog_sync_respects_feature_flag(client, agent, echo_tool, monkeypatch):
    monkeypatch.setattr(settings, "tool_catalog_enabled", True)
    catalog = client.post("/api/v1/tool-catalogs", json={"name": "Test package", "tool_names": ["echo"]}).json()
    key = "catalog:" + catalog["id"]
    url = "/api/v1/agents/" + agent["id"]
    payload = {"packages": [key]}
    plan = client.post(url + "/capability-plan", json=payload).json()
    assert plan["labels"][key] == "Test package"
    assert plan["next"] == ["echo"]
    monkeypatch.setattr(settings, "tool_catalog_enabled", False)
    hidden = client.post(url + "/capability-plan", json=payload).json()
    assert hidden["invalid"] and key not in hidden["packages"]
    response = client.patch(
        url, json={"tool_scope": "allowlist", "tool_sync": {**payload, "revision": plan["revision"]}}
    )
    assert response.status_code == 409


def test_sync_cannot_inject_unknown_manual_binding(client, agent):
    url = "/api/v1/agents/" + agent["id"]
    payload = {"tool_names": ["missing.tool"]}
    plan = client.post(url + "/capability-plan", json=payload).json()
    assert plan["unknown"] == ["missing.tool"]
    response = client.patch(
        url, json={"tool_scope": "allowlist", "tool_sync": {**payload, "revision": plan["revision"]}}
    )
    assert response.status_code == 422
    assert client.get(url).json()["tool_names"] == []

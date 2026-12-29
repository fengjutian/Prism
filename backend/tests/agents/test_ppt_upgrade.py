"""Verify that the editor can upgrade an existing PPT agent through the public API."""

from app.db.session import SessionLocal
from app.services.tooling.office.deck import deck_pipeline
from app.services.tooling.office.local import local_catalog


def test_ppt_template_upgrade_preserves_existing_agent(client):
    with SessionLocal() as db:
        local_catalog.register(db)
        db.commit()
    uri = "/api/v1/agent-templates/deck-builder"
    response = client.post(f"{uri}/instantiate", json={"locale": "zh"})
    assert response.status_code == 201, response.text
    agent = response.json()["agent"]
    url = f"/api/v1/agents/{agent['id']}"
    old = client.patch(url, json={"tool_names": ["ppt.create"], "system_prompt": "custom"})
    assert old.status_code == 200, old.text
    template = client.get(uri, params={"locale": "zh"}).json()
    local = [tool for tool in template["bundled_tools"] if tool.startswith("ppt.")]
    assert {"ppt.review", "ppt.redesign", "ppt.versions", "ppt.rollback"} <= set(local)
    assert set(deck_pipeline.TOOLS) <= set(local)
    update = client.patch(url, json={"tool_names": local})
    assert update.status_code == 200, update.text
    assert update.json()["system_prompt"] == "custom"
    saved = client.patch(url, json={"system_prompt": template["content"]})
    assert saved.status_code == 200, saved.text
    result = saved.json()
    assert result["tool_names"] == local
    assert result["system_prompt"] == template["content"]
    for key in ("id", "model", "name", "quick_prompts", "skill_names"):
        assert result[key] == agent[key]


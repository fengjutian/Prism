"""Integration checks for the advertised contract and bounded protocol recovery."""

import asyncio
import json

import httpx
import pytest

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.entities import Agent, PolicyRule
from app.services.agents.tools.run_tools import available_tool_specs
from app.services.model_providers.model_gateway import OpenAICompatibleProvider
from app.services.tooling.office.local import local_catalog
from app.services.tooling.workspace.local_directory import local_directory_grant_key


@pytest.mark.parametrize("model", ["MiniMax-M3.1-Flash", "local/custom", "other-provider"])
def test_compact_tool_request_through_gateway(client, agent, monkeypatch, tmp_path, model):
    config = tmp_path / "grant.txt"
    config.write_text(str(tmp_path), encoding="utf8")
    monkeypatch.setattr(settings, "local_directory_config_file", str(config))
    with SessionLocal() as db:
        local_catalog.register(db)
        row = db.get(Agent, agent["id"])
        row.model = model
        row.directory_guard_enabled = True
        row.local_directory_access = "edit"
        row.local_directory_grant_key = local_directory_grant_key(row.id)
        row.tool_names = ["ppt.create_deck"]
        db.add(PolicyRule(agent_id=row.id, tool_name="ppt.create_deck", effect="allow", priority=100))
        db.commit()
        tools = available_tool_specs(db, agent=row)
        spec = next(t["function"] for t in tools if t["function"]["name"] == "ppt.create_deck")
        keys = spec["parameters"]["properties"]["slides"]["items"]["properties"]
        assert "data" in keys and "elements" in keys
    slides = [
        {"title": "Support", "text": "Training", "notes": "Example"},
        {
            "title": "Sample",
            "data": {"Pass": 102, "Refund": 12, "Other": 6},
            "conclusion": "85% passed",
            "notes": "120 replies",
        },
        {"title": "Process", "steps": ["Repair", "Test", "Approve"], "notes": "Approval pending"},
    ]
    response = client.post(
        f"/api/v1/agents/{agent['id']}/tools/ppt.create_deck/invoke", json={"arguments": {"slides": slides}}
    )
    assert response.status_code == 200, response.text[:350]
    data = response.json()
    assert data["status"] == "succeeded", str(data)[:350]
    assert data["result"]["validation"]["generation"]["built_pages"] == [1, 2, 3]


def test_bad_native_json_retries_once_with_original_tool_set(monkeypatch):
    monkeypatch.setattr(settings, "model_api_key", "sk-test")
    requests = []

    def handler(request):
        requests.append(json.loads(request.content))
        fn = {"name": "echo", "arguments": "{" if len(requests) == 1 else '{"text":"ok"}'}
        return httpx.Response(200, json={"choices": [{"message": {"tool_calls": [{"id": "t", "function": fn}]}}]})

    provider = OpenAICompatibleProvider(transport=httpx.MockTransport(handler))
    tools = [{"type": "function", "function": {"name": "echo", "parameters": {"type": "object"}}}]
    reply = asyncio.run(
        provider.generate(model="test", messages=[{"role": "user", "content": "test"}], tools=tools)
    )
    assert reply.tool_calls[0].arguments == {"text": "ok"}
    assert len(requests) == 2 and requests[0]["tools"] == requests[1]["tools"]

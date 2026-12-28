import sys
from pathlib import Path

import pytest

from app.core.config import McpServerConfig, settings
from app.services.agents.runtime import agent_runtime
from app.services.model_providers.model_gateway import ModelReply, ToolCall
from app.services.tooling.core.gateway import _mounted_skill_names


def test_skill_metadata_excludes_paths_and_undeclared_values():
    config = {"inputs": [{"argument": key, "source": "skill"} for key in ("a", "b", "c")]}
    arguments = {"a": "report:private/path", "b": "report:second", "c": " ", "extra": "other:path"}
    assert _mounted_skill_names(config, arguments) == ("report",)


@pytest.mark.parametrize("remote,expected", [("echo", "succeeded"), ("missing", "failed")])
def test_mcp_service_in_run_events(client, agent, conversation, monkeypatch, remote, expected):
    fixture = Path(__file__).resolve().parents[1] / "fixtures" / "mcp_echo_server.py"
    server = McpServerConfig(command=sys.executable, args=[str(fixture)], timeout_seconds=20)
    monkeypatch.setattr(settings, "mcp_servers", {"local-test": server})
    tool = "local_echo"
    response = client.post(
        "/api/v1/tools",
        json={
            "name": tool,
            "description": "Echo",
            "execution_type": "mcp",
            "input_schema": {"type": "object", "properties": {"text": {"type": "string"}}},
            "config": {"server": "local-test", "tool": remote},
        },
    )
    assert response.status_code == 201, response.text
    client.post(
        "/api/v1/policy-rules",
        json={
            "agent_id": agent["id"],
            "tool_name": tool,
            "effect": "allow",
            "priority": 100,
        },
    )

    class Scripted:
        called = False

        async def generate(self, *, model, messages, tools=None):
            if self.called:
                return ModelReply(text="Done")
            self.called = True
            call = ToolCall(id="c1", name=tool, arguments={"text": "secret"})
            return ModelReply(text="", tool_calls=(call,))

    provider = Scripted()
    monkeypatch.setattr(agent_runtime, "get_model_provider", lambda: provider)
    result = client.post(f"/api/v1/conversations/{conversation['id']}/messages", json={"content": "echo"})
    assert result.status_code == 200, result.text
    events = client.get(f"/api/v1/runs/{result.json()['run_id']}/events").json()["items"]
    payload = next(e["payload"] for e in events if e["type"] == "tool.result")
    assert payload["mcp_service"] == "local-test"
    assert payload["status"] == expected
    assert "arguments" not in payload and "config" not in payload

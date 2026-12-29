from app.core.config import settings
from app.services.agents.runtime import agent_runtime
from app.services.model_providers.model_gateway import ModelReply, ToolCall
from tests.tooling.test_tool_search import RecordingProvider, _register_tools, _send


class SearchProvider(RecordingProvider):
    def __init__(self):
        super().__init__()
        self.rounds = []

    async def generate(self, *, model, messages, tools=None):
        self.rounds.append({s["function"]["name"] for s in tools or []})
        if len(self.rounds) == 1:
            return ModelReply(
                text="",
                tool_calls=(ToolCall(id="find", name="tool_search", arguments={"query": "demo_7"}),),
            )
        return ModelReply(text="OK")


def test_search_promotes_hidden_binding_in_next_model_round(client, monkeypatch):
    agent = client.post("/api/v1/agents", json={"name": "Dynamic"}).json()
    _register_tools(client, agent["id"], 8)
    response = client.patch(
        "/api/v1/agents/" + agent["id"],
        json={"tool_scope": "allowlist", "tool_names": [f"demo_{i}" for i in range(8)]},
    )
    assert response.status_code == 200
    provider = SearchProvider()
    monkeypatch.setattr(agent_runtime, "get_model_provider", lambda: provider)
    monkeypatch.setattr(settings, "tool_search_enabled", True)
    monkeypatch.setattr(settings, "tool_search_min_tools", 1)
    monkeypatch.setattr(settings, "tool_search_top_k", 1)
    monkeypatch.setattr(settings, "tool_search_ranking", "lexical")
    _send(client, agent, "demo_0")
    assert "demo_7" not in provider.rounds[0]
    assert "demo_7" in provider.rounds[1]


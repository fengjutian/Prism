from types import SimpleNamespace

from app.api.v1.conversations import text_assist
from app.services.agents.runtime import agent_runtime
from app.services.agents.runtime.chat_limits import ceiling, unavailable
from app.services.model_providers.model_gateway import ModelReply
from tests.knowledge.test_memory import CapturingProvider


def test_exclusion_and_private_turn(client, conversation, monkeypatch):
    provider = CapturingProvider()
    monkeypatch.setattr(agent_runtime, "get_model_provider", lambda: provider)
    path = "/api/v1/conversations/" + conversation["id"]
    url = path + "/controls"
    assert client.get(url).json()["temporary"] is False
    assert client.put(url, json={"excluded": ["foreign"]}).status_code == 422
    assert client.put(url, json={"turns": -1}).status_code == 422
    assert client.post(path + "/messages", json={"content": "secret_z19"}).status_code == 200
    mid = client.get(path + "/messages").json()["items"][0]["id"]
    options = {"temporary": True, "excluded": [mid], "turns": 2}
    assert client.put(url, json=options).status_code == 200
    assert client.get(url).json()["excluded"] == [mid]
    assert client.post(path + "/messages", json={"content": "followup"}).status_code == 200
    assert "secret_z19" not in str(provider.calls[-1])
    assert "followup" in str(provider.calls[-1])
    assert client.put(url, json={}).status_code == 200
    assert client.post(path + "/messages", json={"content": "again"}).status_code == 200
    assert "secret_z19" in str(provider.calls[-1])


def test_ceiling_and_private_tools():
    run = SimpleNamespace(chat_controls={"seconds": 60, "temporary": True})
    assert ceiling(run, "seconds", 30) == 30
    assert ceiling(run, "seconds", 0) == 60
    assert ceiling(run, "calls", 7) == 7
    assert unavailable(run, "memory_save")
    assert unavailable(run, "memory_search")
    assert not unavailable(run, "write_todos")


def test_review_actions(client, agent, monkeypatch):
    provider = CapturingProvider([ModelReply(text="checked") for _ in range(3)])
    monkeypatch.setattr(text_assist, "get_model_provider", lambda: provider)
    for kind in ("conflicts", "coverage", "reflect"):
        response = client.post(
            "/api/v1/agents/" + agent["id"] + "/text-assist", json={"kind": kind, "draft": "test"}
        )
        assert response.json() == {"text": "checked"}

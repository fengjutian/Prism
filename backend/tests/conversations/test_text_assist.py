"""文案辅助：草稿润色与标题建议。

覆盖「建议只读、确认才写」的主路径之外的分支：空输入、缺会话、跨 Agent 的会话、
未知 Agent，以及草稿长度上限。这些分支都不该打到模型上。
"""

from app.api.v1.conversations import text_assist
from app.services.model_providers.model_gateway import ModelReply
from tests.knowledge.test_memory import CapturingProvider

URL = "/api/v1/agents/{agent_id}/text-assist"


def test_optimize_draft(client, agent, monkeypatch):
    provider = CapturingProvider([ModelReply(text="optimized")])
    monkeypatch.setattr(text_assist, "get_model_provider", lambda: provider)
    response = client.post(_url(agent["id"]), json={"kind": "optimize", "draft": "build todo"})
    assert response.json() == {"text": "optimized"}


def _url(agent_id: str) -> str:
    return URL.format(agent_id=agent_id)


def _error_code(response) -> str:
    return response.json()["error"]["code"]


def test_text_suggestions_leave_draft_and_title_unapplied(client, agent, conversation, monkeypatch):
    provider = CapturingProvider([ModelReply(text="Polished draft"), ModelReply(text=" Suggested\n title ")])
    monkeypatch.setattr(text_assist, "get_model_provider", lambda: provider)
    url = _url(agent["id"])
    response = client.post(url, json={"kind": "draft", "draft": "draft"})
    assert response.status_code == 200, response.text
    assert response.json() == {"text": "Polished draft"}
    path = f"/api/v1/conversations/{conversation['id']}"
    response = client.post(path + "/messages", json={"content": "Plan the next sprint"})
    assert response.status_code == 200, response.text
    response = client.post(url, json={"kind": "title", "conversation_id": conversation["id"]})
    assert response.status_code == 200, response.text
    assert response.json() == {"text": "Suggested title"}
    assert client.get(path).json()["title"] == conversation["title"]


def test_blank_draft_is_rejected_before_calling_the_model(client, agent):
    response = client.post(_url(agent["id"]), json={"kind": "draft", "draft": "   "})
    assert response.status_code == 422, response.text
    assert _error_code(response) == "validation_error"


def test_draft_longer_than_the_limit_is_rejected(client, agent):
    response = client.post(_url(agent["id"]), json={"kind": "draft", "draft": "x" * 16001})
    assert response.status_code == 422, response.text
    assert _error_code(response) == "validation_error"


def test_title_suggestion_requires_a_conversation(client, agent):
    response = client.post(_url(agent["id"]), json={"kind": "title"})
    assert response.status_code == 422, response.text
    assert _error_code(response) == "validation_error"


def test_conversation_of_another_agent_is_not_found(client, agent, conversation):
    other = client.post("/api/v1/agents", json={"name": "另一个 Agent"})
    assert other.status_code == 201, other.text
    response = client.post(
        _url(other.json()["id"]),
        json={"kind": "title", "conversation_id": conversation["id"]},
    )
    assert response.status_code == 404, response.text
    assert _error_code(response) == "not_found"


def test_unknown_agent_is_not_found(client):
    response = client.post(_url("does-not-exist"), json={"kind": "draft", "draft": "x"})
    assert response.status_code == 404, response.text
    assert _error_code(response) == "not_found"


def test_unknown_kind_is_rejected(client, agent):
    response = client.post(_url(agent["id"]), json={"kind": "summary", "draft": "x"})
    assert response.status_code == 422, response.text
    assert _error_code(response) == "validation_error"

from app.api.v1.conversations import text_assist
from app.services.model_providers.model_gateway import ModelReply
from tests.knowledge.test_memory import CapturingProvider


def test_text_suggestions_leave_draft_and_title_unapplied(client, agent, conversation, monkeypatch):
    provider = CapturingProvider([ModelReply(text="Polished draft"), ModelReply(text=" Suggested\n title ")])
    monkeypatch.setattr(text_assist, "get_model_provider", lambda: provider)
    url = f"/api/v1/agents/{agent['id']}/text-assist"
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

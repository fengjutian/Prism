import json

import pytest

from app.core.config import settings
from app.services.agents.delivery.online_review import ABSTAIN
from app.services.agents.runtime import agent_runtime
from app.services.model_providers.model_gateway import (
    ModelProvider,
    ModelReply,
    ReasoningDelta,
    StreamDone,
    TextDelta,
)


@pytest.mark.parametrize("outcome", ["correct", "reject", "error", "missing"])
def test_online_review(client, agent, conversation, monkeypatch, outcome):
    monkeypatch.setattr(settings, "knowledge_review_models", {"default": {agent["id"]: "judge"}})
    root = "/api/v1/knowledge-bases"
    base = client.post(root, json={"name": "policy"}).json()["id"]
    assert (
        client.post(
            root + "/" + base + "/documents", json={"name": "travel", "content": "travel allowance 450"}
        ).status_code
        == 201
    )
    url = "/api/v1/conversations/" + conversation["id"]
    if outcome != "missing":
        assert client.patch(url, json={"knowledge_base_ids": [base]}).status_code == 200
    calls = []

    class Fake(ModelProvider):
        async def stream(self, *, model, messages, tools=None):
            if model != "judge":
                yield ReasoningDelta(text="secret-reasoning")
                text = "wrong-draft"
            else:
                calls.append(model)
                if outcome == "error":
                    text = "invalid"
                elif len(calls) == 2:
                    text = "travel allowance 450"
                else:
                    ok = outcome == "correct" and len(calls) == 3
                    text = json.dumps(
                        [
                            {
                                "sentence": 0,
                                "verdict": "supported" if ok else "unsupported",
                                "source": 0,
                                "quote": "travel allowance 450" if ok else "",
                            }
                        ]
                    )
            yield TextDelta(text=text)
            yield StreamDone(reply=ModelReply(text=text))

    monkeypatch.setattr(agent_runtime, "get_model_provider", Fake)
    response = client.post(url + "/messages/stream", json={"content": "travel allowance"})
    assert response.status_code == 200
    assert "secret-reasoning" not in response.text and "wrong-draft" not in response.text
    events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
    expected = "travel allowance 450" if outcome == "correct" else ABSTAIN
    assert events[-1]["assistant_message"]["content"] == expected, events[-1]
    summary = events[-1]["assistant_message"]["verification"]
    assert (
        summary["outcome"]
        == {"correct": "corrected", "missing": "missing_evidence", "error": "unavailable", "reject": "rejected"}[
            outcome
        ]
    )
    if outcome == "correct":
        assert summary["sources"] == ["K1"] and summary["attempts"] == 2
        assert summary["checked"] == summary["supported"] == 1
    assert len(calls) == {"missing": 0, "error": 1, "reject": 3, "correct": 3}[outcome]
    saved = client.get(url + "/messages").json()
    assert "wrong-draft" not in str(saved) and expected in str(saved)


def test_online_blocking(client, agent, conversation, monkeypatch):
    monkeypatch.setattr(settings, "knowledge_review_models", {"default": {agent["id"]: "judge"}})
    response = client.post(f"/api/v1/conversations/{conversation['id']}/messages", json={"content": "policy"})
    assert response.status_code == 200
    assert response.json()["assistant_message"]["content"] == ABSTAIN

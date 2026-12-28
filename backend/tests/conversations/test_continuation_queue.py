import asyncio
import time
from unittest.mock import Mock

from app.core.errors import AppError, ErrorCode
from app.services.agents.planning.continuation import shrink
from app.services.agents.runtime import agent_runtime
from app.services.agents.runtime.task_assist import retry_stream
from app.services.model_providers.model_gateway import ModelReply
from tests.knowledge.test_memory import CapturingProvider


def test_outbox_persists_claims_and_runs(client, conversation):
    path = "/api/v1/conversations/" + conversation["id"]
    queue = path + "/outbox"
    assert client.get(queue).json()["items"] == []
    for index in range(2):
        payload = {"revision": index, "action": "add", "text": "request " + str(index)}
        assert client.post(queue, json=payload).status_code == 200
        assert client.post(queue, json=payload).status_code == 409
    assert len(client.get(queue).json()["items"]) == 2
    assert client.post(queue, json={"revision": 2, "action": "start"}).status_code == 200
    for _ in range(100):
        result = client.get(queue).json()
        if not result["running"]:
            break
        time.sleep(0.05)
    assert not result["items"], result
    assert [m["content"] for m in client.get(path + "/messages").json()["items"] if m["role"] == "user"] == [
        "request 0",
        "request 1",
    ]


def test_independent_followup(client, conversation, monkeypatch):
    path = "/api/v1/conversations/" + conversation["id"]
    provider = CapturingProvider(
        [
            ModelReply(text=text)
            for text in [
                '{"criteria":["give both"],"question":""}',
                "first",
                '{"verdict":"repair","missing":["second"]}',
                "both",
                '{"verdict":"pass","missing":[]}',
            ]
        ]
    )
    monkeypatch.setattr(agent_runtime, "get_model_provider", lambda: provider)
    assert client.put(path + "/controls", json={"independent_review": True, "continuations": 1}).is_success
    result = client.post(path + "/messages", json={"content": "give both"})
    assert result.is_success, result.text
    assert result.json()["assistant_message"]["content"] == "both"
    assert len(provider.calls) == 5
    assert "second" in str(provider.calls[3])


def test_shrink_keeps_last_request():
    messages = [
        {"role": "system", "content": "rules"},
        {"role": "user", "content": "x" * 3000},
        {"role": "assistant", "content": "draft"},
        {"role": "user", "content": "goal"},
    ]
    assert shrink(messages, Mock(), 1)
    assert messages[0]["content"] == "rules" and messages[-1]["content"] == "goal"


def test_retry_context_once():
    calls = []

    async def stream():
        calls.append(1)
        if len(calls) == 1:
            raise AppError(ErrorCode.MODEL_PROVIDER_ERROR, "limit", details={"context_overflow": True})
        yield "ok"

    async def consume():
        return [e async for e in retry_stream(stream, Mock(), 1, overflow=lambda: True)]

    assert asyncio.run(consume()) == ["ok"]
    assert len(calls) == 2


def test_queue_stops_on_failure(client, conversation, monkeypatch):
    async def fail(*args):
        raise ConnectionError

    monkeypatch.setattr("app.api.v1.conversations.outbox.send_message", fail)
    queue = "/api/v1/conversations/" + conversation["id"] + "/outbox"
    for i in range(2):
        assert client.post(queue, json={"revision": i, "action": "add", "text": str(i)}).is_success
    assert client.post(queue, json={"revision": 2, "action": "start"}).is_success
    for _ in range(100):
        result = client.get(queue).json()
        if result["notice"]:
            break
        time.sleep(0.05)
    assert result["notice"] and result["paused"] and len(result["items"]) == 2
    assert client.post(queue, json={"revision": result["revision"], "action": "start"}).status_code == 409
    ack = {"revision": result["revision"], "action": "acknowledge", "item": result["items"][0]["id"]}
    assert client.post(queue, json=ack).json()["items"] == result["items"][1:]

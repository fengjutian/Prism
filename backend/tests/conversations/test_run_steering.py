import asyncio
from concurrent.futures import ThreadPoolExecutor
from queue import Queue
from types import SimpleNamespace

from app.api.v1.conversations import messages as routes
from app.core.request_context import run_id_var
from app.services.agents import agent_runtime
from app.services.agents.chat_control import pending
from app.services.model_providers.model_gateway import ModelProvider, ModelReply, StreamDone, ToolCall
from tests.conversations.test_streaming_api import stream_events


def test_change_running_model_goal_and_document(client, conversation, monkeypatch):
    queue = Queue()
    received = []

    class Provider(ModelProvider):
        async def stream(self, *, model, messages, tools=None):
            if model == "new-model":
                received.append(str(messages))
                yield StreamDone(reply=ModelReply(text="new response"))
                return
            queue.put(run_id_var.get())
            async with asyncio.timeout(10):
                while run_id_var.get() not in pending:
                    await asyncio.sleep(0.01)
            yield StreamDone(
                reply=ModelReply(tool_calls=(ToolCall(id="old", name="echo", arguments={"text": "old"}),))
            )

    async def enabled(principal):
        return SimpleNamespace(models=["new-model"])

    monkeypatch.setattr(routes, "enabled_models", enabled)
    monkeypatch.setattr(agent_runtime, "get_model_provider", Provider)
    cid = conversation["id"]
    with ThreadPoolExecutor(max_workers=1) as pool:
        response = pool.submit(stream_events, client, cid)
        rid = queue.get(timeout=10)
        path = f"/api/v1/conversations/{cid}/runs/{rid}/steer"
        assert client.post(path, json={"text": "change", "model": "disabled"}).status_code == 422
        result = client.post(
            path, json={"text": "new task", "model": "new-model", "goal": True, "document": "note.md\nnew note"}
        )
        assert result.status_code == 204, result.text
        events = response.result(timeout=10)
    assert events[-1]["assistant_message"]["content"] == "new response"
    assert "new task" in received[0] and "new note" in received[0]


def test_no_unverified_completion(client, conversation, monkeypatch):
    class Provider(ModelProvider):
        async def stream(self, *, model, messages, tools=None):
            yield StreamDone(reply=ModelReply(text="已修复，测试全部通过"))

    monkeypatch.setattr(agent_runtime, "get_model_provider", Provider)
    events = stream_events(client, conversation["id"], "修复错误")
    assert "未能确认" in events[-1]["assistant_message"]["content"]
    assert "测试全部通过" not in str(events)

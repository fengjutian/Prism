import asyncio
from concurrent.futures import ThreadPoolExecutor
from queue import Queue
from types import SimpleNamespace

from app.api.v1.conversations import messages as routes
from app.core.request_context import run_id_var
from app.db.session import SessionLocal
from app.models.entities import Message
from app.services.agents.runtime import agent_runtime
from app.services.agents.runtime.chat_control import pending
from app.services.model_providers.model_gateway import (
    ModelProvider,
    ModelReply,
    ReasoningDelta,
    StreamDone,
    ToolCall,
)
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
    """模型空口声称「已修复，测试全部通过」：平台不能把它当成交付。

    交付验收门禁（`services/agents/planning/delivery_plan.py` + `agent_harness._finish`）的口径：

    1. 这段声明先被降级成「未能确认任务完成」，原始声明只作为**明确标注未核实**的原文引用；
    2. 运行以「交付验收未通过」收尾（`delivery_incomplete`），不会以「已完成」收场。

    旧口径（2026-12-24 之前）是「运行成功 + 一句未能确认」；门禁落地后失败态更明确，
    这里按新口径断言。
    """

    class Provider(ModelProvider):
        async def stream(self, *, model, messages, tools=None):
            yield ReasoningDelta(text="检查后发现证据不足")
            yield StreamDone(reply=ModelReply(text="已修复，测试全部通过"))

    monkeypatch.setattr(agent_runtime, "get_model_provider", Provider)
    events = stream_events(client, conversation["id"], "修复错误")

    # 1. 没有以「已完成」收尾。
    assert events[-1]["type"] == "error", events[-1]
    assert events[-1]["code"] == "delivery_incomplete"

    # 2. 平台明确告诉用户「未能确认」，且这句话排在原始声明之前。
    text = str(events)
    assert "未能确认" in text
    assert text.index("未能确认") < text.index("已修复，测试全部通过")

    # 3. 即使被交付门禁改写成失败提示，模型思考过程仍然落库。
    with SessionLocal() as db:
        saved = (
            db.query(Message)
            .filter(Message.conversation_id == conversation["id"], Message.role == "assistant")
            .order_by(Message.created_at.desc())
            .first()
        )
        assert saved is not None
        assert saved.reasoning == "检查后发现证据不足"


def test_bound_but_denied_tool_is_reported_when_delivery_fails(
    client, agent, conversation, echo_tool, monkeypatch
):
    client.patch(f"/api/v1/agents/{agent['id']}", json={"tool_names": [echo_tool["name"]]})

    class Provider(ModelProvider):
        async def stream(self, *, model, messages, tools=None):
            yield StreamDone(reply=ModelReply(text="已修复，测试全部通过"))

    monkeypatch.setattr(agent_runtime, "get_model_provider", Provider)
    events = stream_events(client, conversation["id"], "修复错误")
    assert events[-1]["type"] == "error"
    assert events[-1]["code"] == "delivery_incomplete"

    with SessionLocal() as db:
        saved = (
            db.query(Message)
            .filter(Message.conversation_id == conversation["id"], Message.role == "assistant")
            .order_by(Message.created_at.desc())
            .first()
        )
        assert saved is not None
        assert "交付验收未通过" in saved.content
        assert "运行能力提示" in saved.content
        assert "没有调用以下工具的权限" in saved.content
        assert echo_tool["name"] in saved.content

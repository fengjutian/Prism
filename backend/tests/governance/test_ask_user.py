"""`ask_user_question`：提问 → 运行暂停 → 回答 → 从检查点续跑。

这条链路和普通审批共用同一套暂停机制，差别只在「续跑时回灌什么」：
审批回灌的是工具执行结果，提问回灌的是用户输入。
"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from threading import Event

from app.db.session import SessionLocal
from app.models.entities import ToolApproval, ToolInvocation
from app.services.agents.runtime import agent_runtime as agent_runtime_module
from app.services.model_providers.model_gateway import ModelProvider, ModelReply, StreamDone, ToolCall
from app.services.tooling.builtin.ask_user import ASK_USER_TOOL, ensure_ask_user_tool

QUESTIONS = {
    "questions": [
        {
            "question": "首页用哪种导航？",
            "header": "导航",
            "options": [
                {"label": "顶部固定", "description": "和原站一致"},
                {"label": "侧边栏", "description": "移动端更好收起"},
            ],
        }
    ]
}


class ScriptedProvider(ModelProvider):
    def __init__(self, replies: list[ModelReply]) -> None:
        self._replies = list(replies)
        self.calls: list[list[dict]] = []

    async def generate(self, *, model, messages, tools=None):
        self.calls.append(list(messages))
        if not self._replies:
            raise AssertionError("provider 调用次数超出脚本预期")
        return self._replies.pop(0)

    async def stream(self, *, model, messages, tools=None):
        yield StreamDone(reply=await self.generate(model=model, messages=messages, tools=tools))


def _use(monkeypatch, provider) -> None:
    monkeypatch.setattr(agent_runtime_module, "get_model_provider", lambda: provider)


def _ask_call() -> ModelReply:
    return ModelReply(
        text="",
        tool_calls=(ToolCall(id="call_ask", name=ASK_USER_TOOL, arguments=QUESTIONS),),
    )


def _allow_ask(client, agent) -> None:
    client.post(
        "/api/v1/policy-rules",
        json={"agent_id": agent["id"], "tool_name": ASK_USER_TOOL, "effect": "allow"},
    )


def test_cancel_while_resuming_after_answer(client, agent, conversation, monkeypatch):
    with SessionLocal() as db:
        ensure_ask_user_tool(db)
        db.commit()
    _allow_ask(client, agent)
    started = Event()

    class WaitingProvider(ScriptedProvider):
        async def generate(self, **kwargs):
            if self.calls:
                started.set()
                await asyncio.sleep(10)
            return await super().generate(**kwargs)

    _use(monkeypatch, WaitingProvider([_ask_call(), ModelReply(text="late")]))
    conversation_id = conversation["id"]
    paused = client.post(f"/api/v1/conversations/{conversation_id}/messages", json={"content": "开始"}).json()
    run_id = paused["run_id"]
    with ThreadPoolExecutor(max_workers=1) as executor:
        answer = executor.submit(
            client.post,
            f"/api/v1/approvals/{paused['approval_id']}/answer",
            json={"answers": [{"question": "首页用哪种导航？", "answer": "顶部固定"}]},
        )
        assert started.wait(timeout=5)
        assert client.post(f"/api/v1/conversations/{conversation_id}/runs/{run_id}/cancel").status_code == 204
        assert answer.result(timeout=5).status_code == 409
    assert client.get(f"/api/v1/runs/{run_id}").json()["status"] == "cancelled"


def test_ask_user_pauses_run(client, agent, conversation, monkeypatch):
    with SessionLocal() as db:
        ensure_ask_user_tool(db)
        db.commit()
    _allow_ask(client, agent)
    _use(monkeypatch, ScriptedProvider([_ask_call(), ModelReply(text="按顶部固定做")]))

    response = client.post(f"/api/v1/conversations/{conversation['id']}/messages", json={"content": "开始复刻"})

    assert response.status_code == 202, response.text
    body = response.json()
    assert body["status"] == "waiting_approval"
    assert body["tool"] == ASK_USER_TOOL

    pending = client.get("/api/v1/approvals", params={"conversation_id": conversation["id"]})
    assert pending.status_code == 200
    assert [item["id"] for item in pending.json()["items"]] == [body["approval_id"]]
    missing = client.get("/api/v1/approvals", params={"conversation_id": "missing-conversation"})
    assert missing.status_code == 404

    with SessionLocal() as db:
        approval = db.get(ToolApproval, body["approval_id"])
        assert approval.arguments == QUESTIONS
        invocation = db.get(ToolInvocation, approval.invocation_id)
        assert invocation.status == "pending_approval"


def test_answer_resume_crash_keeps_answer_and_records_diagnostics(client, agent, conversation, monkeypatch):
    with SessionLocal() as db:
        ensure_ask_user_tool(db)
        db.commit()
    _allow_ask(client, agent)
    _use(monkeypatch, ScriptedProvider([_ask_call()]))
    paused = client.post(f"/api/v1/conversations/{conversation['id']}/messages", json={"content": "开始"}).json()

    async def crash(*args, **kwargs):
        raise RuntimeError("private exception text")

    monkeypatch.setattr(agent_runtime_module.AgentRuntime, "resume", crash)
    request_id = "req_answer_resume_crash"
    response = client.post(
        f"/api/v1/approvals/{paused['approval_id']}/answer",
        headers={"X-Request-ID": request_id},
        json={"answers": [{"question": "首页用哪种导航？", "answer": "顶部固定"}]},
    )
    assert response.status_code == 500
    assert "private exception text" not in response.text
    with SessionLocal() as db:
        approval = db.get(ToolApproval, paused["approval_id"])
        assert approval.status == "approved"
        invocation = db.get(ToolInvocation, approval.invocation_id)
        assert invocation.result["answers"][0]["answer"] == "顶部固定"

    run = client.get(f"/api/v1/runs/{paused['run_id']}").json()
    assert run["status"] == "failed"
    logs = client.get("/api/v1/run-logs", params={"request_id": request_id, "event_type": "run.failed"}).json()
    assert logs["total"] == 1
    payload = logs["items"][0]["payload"]
    assert payload["request_id"] == request_id
    assert payload["stage"] == "answer_resume"
    assert payload["exception_type"] == "RuntimeError"
    assert payload["iteration"] == 1
    assert "private exception text" not in str(payload)


def test_answer_resumes_with_user_choice(client, agent, conversation, monkeypatch):
    with SessionLocal() as db:
        ensure_ask_user_tool(db)
        db.commit()
    _allow_ask(client, agent)
    provider = ScriptedProvider([_ask_call(), ModelReply(text="按顶部固定做，开始实现")])
    _use(monkeypatch, provider)

    paused = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages", json={"content": "开始复刻"}
    ).json()

    answered = client.post(
        f"/api/v1/approvals/{paused['approval_id']}/answer",
        json={
            "answers": [
                {"question": "首页用哪种导航？", "answer": "顶部固定"},
            ]
        },
    )

    assert answered.status_code == 200, answered.text
    assert answered.json()["assistant_message"]["content"] == "按顶部固定做，开始实现"

    # 模型第二次请求里应当带着用户的回答（作为 tool 消息）
    tool_message = next(message for message in reversed(provider.calls[-1]) if message["role"] == "tool")
    assert "顶部固定" in tool_message["content"]

    with SessionLocal() as db:
        approval = db.get(ToolApproval, paused["approval_id"])
        assert approval.status == "approved"
        invocation = db.get(ToolInvocation, approval.invocation_id)
        assert invocation.status == "succeeded"
        assert invocation.result["answers"][0]["answer"] == "顶部固定"


def test_answer_rejects_non_question_approval(client, agent, conversation, monkeypatch):
    # 普通审批（echo）不能用 /answer
    client.post(
        "/api/v1/tools",
        json={
            "name": "echo",
            "description": "回显",
            "input_schema": {
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
                "additionalProperties": False,
            },
            "requires_approval": True,
        },
    )
    client.post(
        "/api/v1/policy-rules",
        json={"agent_id": agent["id"], "tool_name": "echo", "effect": "allow"},
    )
    _use(
        monkeypatch,
        ScriptedProvider(
            [
                ModelReply(text="", tool_calls=(ToolCall(id="call_1", name="echo", arguments={"text": "hi"}),)),
                ModelReply(text="完成"),
            ]
        ),
    )
    paused = client.post(f"/api/v1/conversations/{conversation['id']}/messages", json={"content": "回显"}).json()

    response = client.post(
        f"/api/v1/approvals/{paused['approval_id']}/answer",
        json={"answers": [{"question": "q", "answer": "a"}]},
    )

    assert response.status_code == 422


def test_ask_tool_requires_approval_flag(client):
    with SessionLocal() as db:
        ensure_ask_user_tool(db)
        db.commit()

    tools = client.get("/api/v1/tools").json()["items"]
    tool = next(item for item in tools if item["name"] == ASK_USER_TOOL)
    assert tool["requires_approval"] is True
    assert tool["default_allowed"] is True

import asyncio
from unittest.mock import Mock

from sqlalchemy import select

from app.api.v1.conversations import outbox
from app.db.session import SessionLocal
from app.models.entities import ChatOutbox
from app.services.agents.delivery.feature_audit import (
    findings,
    inspect_source,
    next_flow,
    observe_audit,
    repair_arguments,
)
from app.services.agents.runtime.task_assist import retry_stream
from app.services.conversations.todos import write_todos
from app.services.model_providers.model_gateway import ModelReply, OpenAICompatibleProvider, StreamDone, ToolCall


def test_unwired():
    d = {
        "sources": {
            "Edit.tsx": inspect_source(
                "Edit.tsx",
                'export function Edit(){return <Button>Go</Button>}\nfetch("/api/edit")\nconst stub=()=>{}',
            )
        }
    }
    assert {i["kind"] for i in findings(d)} == {"placeholder", "entry", "button", "api"}
    d["sources"]["App.tsx"] = inspect_source("App.tsx", 'import Edit from "./Edit"')
    d["sources"]["routes.py"] = inspect_source("routes.py", '@app.get("/api/edit")')
    assert {i["kind"] for i in findings(d)} == {"button", "placeholder"}


def test_saved_plan_and_checks(client, conversation):
    cid = conversation["id"]
    path = f"/api/v1/conversations/{cid}/controls"
    todos = [{"content": "open panel", "status": "in_progress"}]
    with SessionLocal() as db:
        write_todos(db, cid, todos)
        db.commit()
    assert client.get(path + "/plan").json()["todos"] == todos
    step = {"action": "click", "selector": "#panel", "state": "visible"}
    assert client.put(path, json={"project_mode": True, "check_steps": [step]}).status_code == 422
    step["target"] = "#start"
    assert client.put(path, json={"project_mode": True, "check_steps": [step]}).is_success
    assert client.get(path).json()["check_steps"] == [step]


def test_steps_and_tool_normalization():
    d = {
        "flow": [{"action": "click", "target": "#go", "selector": "#open", "state": "visible"}],
        "restricted": False,
        "project": True,
    }
    call = next_flow(d, ["workspace.compare_interaction"])
    assert not next_flow(d, ["workspace.compare_interaction"])
    observe_audit(d, call, {"matched": True, "steps": [{"matched": True}]}, False, Mock(), 1)
    assert d["flow_passed"]
    reply = ModelReply(tool_calls=(ToolCall(id="1", name="read", arguments={"n": "3", "path": "42"}),))
    result = repair_arguments(
        reply,
        [{"function": {"name": "read", "parameters": {"properties": {"n": {"type": "integer"}}}}}],
        Mock(),
        1,
    )
    assert result.tool_calls[0].arguments == {"n": 3, "path": "42"}


def test_empty_then_truncated():
    calls = []

    async def factory():
        calls.append(True)
        if len(calls) == 1:
            yield StreamDone(reply=ModelReply())
        else:
            yield StreamDone(
                reply=OpenAICompatibleProvider._parse_whole_body(
                    b'{"choices":[{"message":{"content":"abc"},"finish_reason":"length"}]}'
                )
            )

    async def extend(prefix):
        assert prefix == "abc"
        yield StreamDone(reply=ModelReply(text="abcdef"))

    async def run():
        return [v async for v in retry_stream(factory, Mock(), 1, extend=extend)]

    assert asyncio.run(run())[-1].reply.text == "abcdef"
    assert len(calls) == 2


def test_schedule_once(client, conversation):
    path = "/api/v1/conversations/" + conversation["id"]
    uri = path + "/outbox"
    assert client.post(uri, json={"action": "add", "text": "hello", "revision": 0}).is_success
    payload = {"action": "schedule", "revision": 1, "delay": 60}
    response = client.post(uri, json=payload)
    assert response.is_success, response.text
    assert response.json()["due"] and "_schedule" not in response.text
    assert client.post(uri, json=payload).status_code == 409
    with SessionLocal() as db:
        row = db.scalar(select(ChatOutbox).where(ChatOutbox.conversation_id == conversation["id"]))
        item = row.items[0]
        row.items = [{**item, "_schedule": {**item["_schedule"], "due": 1}}]
        db.commit()

    async def run():
        outbox.schedule_due()
        outbox.schedule_due()
        await asyncio.gather(*list(outbox._workers))

    asyncio.run(run())
    assert not client.get(uri).json()["items"]
    assert len([m for m in client.get(path + "/messages").json()["items"] if m["role"] == "user"]) == 1

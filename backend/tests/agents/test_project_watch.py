import asyncio
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock, Mock

from app.core.errors import AppError, ErrorCode
from app.core.request_context import run_id_var
from app.db.session import SessionLocal
from app.models.entities import Run
from app.services.agents.delivery.project_watch import track_project
from app.services.agents.recovery import task_recovery
from app.services.agents.recovery.unattended import resume_one
from app.services.agents.runtime import agent_runtime
from app.services.agents.runtime.task_assist import retry_stream
from app.services.model_providers.model_gateway import ModelProvider, ModelReply, StreamDone, ToolCall
from app.services.tooling.workspace.directory_tree import ensure_local_directory_tree_tools
from app.services.tooling.workspace.local_directory import ensure_local_directory_tool
from tests.agents.test_agent_tool_loop import ScriptedProvider, _use
from tests.conversations.test_streaming_api import stream_events
from tests.tooling.test_workspace_actions import project as project  # noqa: F401


def test_project_scan(client, agent, monkeypatch, project):  # noqa: F811
    root, _ = project
    (root / "pyproject.toml").write_text("")
    (root / "billing.py").write_text("")
    with SessionLocal() as db:
        ensure_local_directory_tree_tools(db)
        ensure_local_directory_tool(db)
        db.commit()
    url = f"/api/v1/agents/{agent['id']}"
    assert client.patch(url, json={"local_directory_access": "edit"}).is_success
    cid = client.post(url + "/conversations", json={"title": "scan", "mode": "craft"}).json()["id"]
    path = "/api/v1/conversations/" + cid
    assert client.put(path + "/controls", json={"project_mode": True}).is_success
    _use(monkeypatch, ScriptedProvider([ModelReply(text="done")]))
    result = client.post(path + "/messages", json={"content": "分析支付代码"})
    assert result.is_success, result.text
    rid = client.get("/api/v1/runs", params={"conversation_id": cid}).json()["items"][0]["id"]
    events = client.get("/api/v1/runs/" + rid + "/events?limit=200").json()["items"]
    scopes = [e["payload"] for e in events if e["type"] == "project.scope"]
    assert scopes, [e["type"] for e in events]
    assert "Python" in scopes[0]["stack"] and "billing.py" in scopes[0]["paths"]
    _use(
        monkeypatch,
        ScriptedProvider(
            [
                ModelReply(
                    tool_calls=(
                        ToolCall(
                            id="source",
                            name="local_directory.create",
                            arguments={"path": "add.py", "text": "def add(a,b): return a+b"},
                        ),
                    )
                ),
                ModelReply(text="done"),
                ModelReply(
                    tool_calls=(
                        ToolCall(
                            id="test",
                            name="local_directory.create",
                            arguments={
                                "path": "test_add.py",
                                "text": "from add import add\ndef test_add(): assert add(1,2)==3",
                            },
                        ),
                    )
                ),
                ModelReply(text="done"),
            ]
        ),
    )
    result = client.post(path + "/messages", json={"content": "开发加法函数"})
    assert result.is_success, result.text
    assert (root / "test_add.py").exists(), result.json()["assistant_message"]["content"]


def test_stall():
    d = {"project": True}
    for i in range(3):
        track_project(d, Obj(name="read", arguments={}), {"text": "x"}, False, Mock(), i)
    assert d["stalled"]
    track_project(d, Obj(name="read", arguments={}), {"text": "y"}, False, Mock(), 4)
    assert not d["stalled"]


def test_rate_limit(monkeypatch):
    sleep = AsyncMock()
    monkeypatch.setattr(asyncio, "sleep", sleep)
    calls = []

    async def source():
        calls.append(True)
        if len(calls) == 1:
            raise AppError(ErrorCode.MODEL_PROVIDER_ERROR, "limit", details={"provider_status": 429})
        yield 1

    async def consume():
        return [x async for x in retry_stream(source, Mock(), 1)]

    assert asyncio.run(consume()) == [1]
    sleep.assert_awaited_once_with(5)


def test_resume_owner(client, conversation, monkeypatch):
    snapshots = []

    class Provider(ModelProvider):
        async def stream(self, *, model, messages, tools=None):
            if not snapshots and not any(m["role"] == "tool" for m in messages):
                yield StreamDone(
                    reply=ModelReply(tool_calls=(ToolCall(id="a", name="echo", arguments={"text": "once"}),))
                )
                return
            if not snapshots:
                with SessionLocal() as db:
                    row = db.get(Run, run_id_var.get())
                    snapshots.append((row.tenant_id, row.id, row.checkpoint, row.checkpoint_iteration))
                raise ValueError("simulated crash")
            yield StreamDone(reply=ModelReply(text="restored"))

    monkeypatch.setattr(agent_runtime, "get_model_provider", Provider)
    cid = conversation["id"]
    assert client.put("/api/v1/conversations/" + cid + "/controls", json={"unattended": True}).is_success
    stream_events(client, cid)
    tenant, rid, checkpoint, iteration = snapshots[0]
    assert checkpoint[0][task_recovery.MARK]["resume_as"]
    with SessionLocal() as db:
        row = db.get(Run, rid)
        row.checkpoint, row.checkpoint_iteration = checkpoint, iteration
        row.status = "running"
        row.finished_at = None
        db.commit()
    monkeypatch.setattr(task_recovery, "dead_worker", lambda *_: True)
    asyncio.run(resume_one(tenant, rid))
    with SessionLocal() as db:
        assert db.get(Run, rid).status == "succeeded"

import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.entities import Run
from app.services.agents.planning.delivery_plan import (
    accept_delivery,
    advance_plan,
    delivery_plan,
    next_delivery_call,
)
from app.services.agents.runtime import agent_runtime
from app.services.model_providers.model_gateway import ModelProvider, ModelReply, StreamDone, ToolCall
from app.services.tooling.workspace.local_directory import ensure_local_directory_tool
from tests.agents.test_live_benchmark import Replay


def test_budget_resume(client, conversation, allow_echo, monkeypatch):
    calls = []

    class Provider(ModelProvider):
        async def stream(self, *, model, messages, tools=None):
            calls.append(messages)
            if len(calls) == 1:
                yield StreamDone(
                    reply=ModelReply(
                        text="",
                        tool_calls=(ToolCall(id="one", name="echo", arguments={"text": "once"}),),
                        prompt_tokens=3,
                        completion_tokens=1,
                    )
                )
                return
            yield StreamDone(reply=ModelReply(text="result", prompt_tokens=5, completion_tokens=2))

    monkeypatch.setattr(agent_runtime, "get_model_provider", Provider)
    monkeypatch.setattr(settings, "max_tokens_per_run", 10)
    path = f"/api/v1/conversations/{conversation['id']}"
    response = client.post(path + "/messages", json={"content": "echo once"})
    rid = response.json()["run_id"]
    with SessionLocal() as db:
        row = db.get(Run, rid)
        assert row.status == "failed" and row.error_code == "budget_exhausted"
        assert row.checkpoint and row.tool_calls == 1
    recover = f"{path}/runs/{rid}/recover"
    assert client.post(recover).status_code == 409
    assert len(calls) == 2
    monkeypatch.setattr(settings, "max_tokens_per_run", 100000)
    resumed = client.post(recover)
    assert resumed.json() == {"state": "succeeded"}, resumed.text
    assert len(calls) == 3
    assert any(m["role"] == "tool" for m in calls[-1])
    assert "_budget_stop" not in calls[-1][0]
    with SessionLocal() as db:
        run = db.get(Run, rid)
        assert run.checkpoint is None and run.tool_calls == 1
        assert run.prompt_tokens == 13 and run.completion_tokens == 5
    assert client.post(recover).status_code == 409


GOAL = (
    "从 input.json 开始沿 next 读取3条，直到 null。每2条创建 p1.json 至 p2.json，"
    "保存 price 的纯数字数组。最后创建 sums.json 存储各批合计。"
)


def test_delivery_limits(client, agent, tmp_path, monkeypatch):
    provider = Replay("test_endurance")
    monkeypatch.setattr(agent_runtime, "get_model_provider", lambda: provider)
    folder = tmp_path / "source"
    folder.mkdir()
    config = tmp_path / "config"
    config.write_text(str(folder), encoding="utf-8")
    monkeypatch.setattr(settings, "local_directory_config_file", str(config))
    monkeypatch.setattr(settings, "max_tool_iterations", 3)
    for name, value, link in [("input", 3, "next.json"), ("next", 7, "end.json"), ("end", -2, None)]:
        (folder / f"{name}.json").write_text(json.dumps({"price": value, "next": link}), encoding="utf-8")
    with SessionLocal() as db:
        ensure_local_directory_tool(db)
        db.commit()
    url = f"/api/v1/agents/{agent['id']}"
    assert client.patch(url, json={"local_directory_access": "edit"}).is_success
    cid = client.post(url + "/conversations", json={"title": "batches", "mode": "craft"}).json()["id"]
    path = f"/api/v1/conversations/{cid}"
    result = client.post(path + "/messages", json={"content": GOAL})
    rid = result.json()["run_id"]
    with SessionLocal() as db:
        row = db.get(Run, rid)
        assert row.status == "failed" and row.error_code == "budget_exhausted"
        assert row.checkpoint_iteration == 3
    assert json.loads((folder / "p1.json").read_text()) == [3, 7]
    assert not (folder / "p2.json").exists()
    recover = f"{path}/runs/{rid}/recover"
    assert client.post(recover).status_code == 409
    monkeypatch.setattr(settings, "max_tool_iterations", 20)
    assert client.post(recover).json() == {"state": "succeeded"}
    assert json.loads((folder / "sums.json").read_text()) == [10, -2]
    assert client.get("/api/v1/tool-invocations", params={"run_id": rid}).json()["total"] == 9


@pytest.mark.parametrize("fault", ["cycle", "traversal", "malformed", "changed", "denied"])
def test_delivery_plan(fault):
    plan = delivery_plan(GOAL)
    recorder = Mock()
    data = {"delivery": {"execution_plan": plan}}
    for i in range(10):
        call = next_delivery_call(plan, {"local_directory.read", "local_directory.create"})
        if not call:
            break
        value = {"price": 1, "next": {0: "next.json", 1: "end.json"}.get(i)}
        if fault == "cycle":
            value["next"] = "input.json"
        if fault == "traversal":
            value["next"] = "../outside.json"
        text = "{" if fault == "malformed" else json.dumps(value)
        if i >= 6:
            text = "[999]"
        advance_plan(
            plan,
            call,
            SimpleNamespace(status="denied" if fault == "denied" else "succeeded", result={"text": text}),
            recorder,
        )
    assert accept_delivery(data, None) == plan["blocked"]
    assert not plan.get("done")
    assert all("price" not in str(event) for event in recorder.event.call_args_list)

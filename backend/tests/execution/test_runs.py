"""Run / RunEvent 持久化：run_id 从日志里的字符串变成可回溯的主体。"""

import pytest

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.entities import ApiKey, AuditLog, Run, RunEvent
from app.services.agents.runtime import agent_runtime as agent_runtime_module
from app.services.execution.runs import finalize_failure
from app.services.model_providers.model_gateway import ModelReply, ToolCall


def _send(client, conversation, text="你好"):
    return client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": text},
    )


def test_run_is_persisted_with_metrics(client, conversation):
    response = _send(client, conversation)
    assert response.status_code == 200
    run_id = response.json()["run_id"]

    run = client.get(f"/api/v1/runs/{run_id}").json()
    assert run["id"] == run_id
    assert run["status"] == "succeeded"
    assert run["conversation_id"] == conversation["id"]
    assert run["iterations"] == 1
    assert run["tool_calls"] == 0
    report = client.get(f"/api/v1/runs/{run_id}/timeline").json()
    assert report["run_id"] == run_id and report["steps"] == []
    assert client.get(f"/api/v1/runs/{run_id}/preview-checks").json() == {"items": []}
    assert run["answer_chars"] > 0
    assert run["prompt_chars"] > 0
    assert run["finished_at"] is not None
    assert run["error_code"] is None


def test_private_run_omits_eval_message_link(client, conversation):
    path = f"/api/v1/conversations/{conversation['id']}/controls"
    assert client.put(path, json={"temporary": True}).status_code == 200
    run_id = _send(client, conversation).json()["run_id"]
    events = client.get(f"/api/v1/runs/{run_id}/events").json()["items"]
    started = next(e for e in events if e["type"] == "run.started")
    assert "user_message_id" not in started["payload"]


def test_run_records_the_api_key(client, conversation):
    run_id = _send(client, conversation).json()["run_id"]

    with SessionLocal() as db:
        run = db.get(Run, run_id)
        assert run is not None
        assert run.key_id is not None
        # key_id 必须指向真实存在的密钥
        assert db.get(ApiKey, run.key_id) is not None


def test_run_events_are_ordered_and_meaningful(client, conversation):
    response = _send(client, conversation).json()
    run_id = response["run_id"]

    page = client.get(f"/api/v1/runs/{run_id}/events").json()
    events = page["items"]

    assert page["total"] == len(events)
    assert [e["seq"] for e in events] == list(range(1, len(events) + 1))
    assert events[0]["type"] == "run.started"
    assert events[0]["payload"]["user_message_id"] == response["user_message"]["id"]
    assert events[-1]["type"] == "run.completed"

    types = [e["type"] for e in events]
    assert "model.request" in types
    assert "model.response" in types


def test_run_logs_list_events_across_runs_and_filter(client, conversation):
    first = _send(client, conversation).json()["run_id"]
    second = _send(client, conversation).json()["run_id"]
    page = client.get("/api/v1/run-logs", params={"event_type": "run.completed", "limit": 1}).json()
    assert page["total"] == 2
    assert page["items"][0]["run_id"] == second
    next_page = client.get(
        "/api/v1/run-logs", params={"event_type": "run.completed", "limit": 1, "offset": 1}
    ).json()
    assert next_page["items"][0]["run_id"] == first
    filtered = client.get("/api/v1/run-logs", params={"run_id": first}).json()
    assert filtered["items"]
    assert {event["run_id"] for event in filtered["items"]} == {first}

    with SessionLocal() as db:
        db.add(AuditLog(run_id=second, request_id="req_run_logs", actor="test", action="test", resource="run"))
        db.add(
            AuditLog(
                request_id="req_legacy_run_logs",
                actor="test",
                action="test",
                resource="run",
                detail={"run_id": first},
            )
        )
        db.commit()
    linked = client.get("/api/v1/run-logs", params={"request_id": "req_run_logs"}).json()
    assert linked["items"]
    assert {event["run_id"] for event in linked["items"]} == {second}
    legacy = client.get("/api/v1/run-logs", params={"request_id": "req_legacy_run_logs"}).json()
    assert {event["run_id"] for event in legacy["items"]} == {first}
    unknown = client.get("/api/v1/run-logs", params={"request_id": "req_missing"}).json()
    assert unknown["total"] == 0


def test_goal_plan_is_readable_through_run_logs(client, conversation):
    """计划要能从 run-logs 读出来——界面的可见面只依赖这一个接口。

    计划本身不落表，每次变更写一条 `task.goal_plan` 事件；
    所以「界面上看得到计划」这件事，成不成立全看这个查询。
    """
    run_id = _send(client, conversation).json()["run_id"]
    with SessionLocal() as db:
        for seq, goal in ((900, "第一版"), (901, "第二版")):
            db.add(
                RunEvent(
                    run_id=run_id,
                    seq=seq,
                    type="task.goal_plan",
                    payload={"plan": {"version": 1, "goal": goal}},
                )
            )
        db.commit()

    page = client.get(
        "/api/v1/run-logs",
        params={"run_id": run_id, "event_type": "task.goal_plan"},
    ).json()
    assert page["total"] == 2
    # 界面只取第一条：最新的计划必须排在最前面。
    assert page["items"][0]["payload"]["plan"]["goal"] == "第二版"


def test_tool_calls_appear_in_run_and_events(client, agent, conversation, allow_echo, monkeypatch):
    class Scripted:
        def __init__(self):
            self._replies = [
                ModelReply(
                    text="",
                    tool_calls=(ToolCall(id="c1", name="echo", arguments={"text": "hi"}),),
                ),
                ModelReply(text="完成"),
            ]

        async def generate(self, *, model, messages, tools=None):
            return self._replies.pop(0)

    monkeypatch.setattr(agent_runtime_module, "get_model_provider", lambda: Scripted())

    run_id = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages", json={"content": "用工具"}
    ).json()["run_id"]

    run = client.get(f"/api/v1/runs/{run_id}").json()
    assert run["iterations"] == 2
    assert run["tool_calls"] == 1

    events = client.get(f"/api/v1/runs/{run_id}/events").json()["items"]
    tool_events = [e for e in events if e["type"] == "tool.result"]
    assert len(tool_events) == 1
    assert tool_events[0]["payload"]["tool"] == "echo"
    assert tool_events[0]["payload"]["status"] == "succeeded"
    (start,) = [e for e in events if e["type"] == "tool.started"]
    result = tool_events[0]["payload"]
    assert start["seq"] < tool_events[0]["seq"]
    assert start["payload"]["span_id"] == result["span_id"]
    assert result["trace_id"] == result["parent_span_id"] == run_id
    assert result["invocation_id"] and result["duration_ms"] >= 0
    assert "arguments" not in start["payload"]
    requests = [e["payload"] for e in events if e["type"] == "model.request"]
    responses = [e["payload"] for e in events if e["type"] == "model.response"]
    assert len({p["span_id"] for p in requests}) == 2
    assert [p["span_id"] for p in requests] == [p["span_id"] for p in responses]
    assert all(p["trace_id"] == run_id and p["duration_ms"] >= 0 for p in responses)
    first, second = [e["payload"]["context_breakdown"] for e in events if e["type"] == "model.request"]
    assert first["conversation"] == len("用工具")
    assert first["tool_definitions"] > 0
    assert first["tool_calls"] == first["tool_results"] == 0
    assert second["tool_calls"] > 0 and second["tool_results"] > 0
    assert second["total_chars"] == sum(count for key, count in second.items() if key != "total_chars")


def test_failed_run_is_recorded(client, conversation, monkeypatch):
    monkeypatch.setattr(settings, "model_provider", "openai_compatible")
    monkeypatch.setattr(settings, "model_api_key", "")

    response = _send(client, conversation)
    assert response.status_code == 424

    runs = client.get("/api/v1/runs", params={"status": "failed"}).json()
    assert runs["total"] == 1
    run = runs["items"][0]
    assert run["error_code"] == "model_not_configured"
    assert run["finished_at"] is not None

    events = client.get(f"/api/v1/runs/{run['id']}/events").json()["items"]
    assert events[-1]["type"] == "run.failed"
    started = next(e for e in events if e["type"] == "run.started")
    messages = client.get(f"/api/v1/conversations/{conversation['id']}/messages").json()["items"]
    assert started["payload"]["user_message_id"]
    assert all(m["id"] != started["payload"]["user_message_id"] for m in messages)


def test_failed_run_preserves_pending_model_events(client, conversation):
    run_id = _send(client, conversation).json()["run_id"]
    with SessionLocal() as db:
        events = db.query(RunEvent).filter_by(run_id=run_id).order_by(RunEvent.seq).all()
        next_seq = events[-1].seq + 1
        db.add(
            RunEvent(
                run_id=run_id,
                seq=next_seq,
                type="model.request",
                payload={"iteration": 19},
            )
        )
        finalize_failure(
            db,
            run_id=run_id,
            error_code="model_timeout",
            error_message="模型请求超出总截止时间",
            fallback={},
        )
        events = db.query(RunEvent).filter_by(run_id=run_id).order_by(RunEvent.seq).all()
        assert [event.type for event in events[-2:]] == ["model.request", "run.failed"]
        assert events[-2].seq == next_seq
        assert events[-2].payload == {"iteration": 19}
        assert events[-1].payload["iteration"] == 19
        assert events[-1].payload["last_event"] == {"type": "model.request", "seq": next_seq}
        assert events[-1].payload["preserved_events"] == 1
        assert db.get(Run, run_id).iterations == 19


def test_list_runs_filters(client, agent, conversation):
    _send(client, conversation)

    assert client.get("/api/v1/runs", params={"agent_id": agent["id"]}).json()["total"] == 1
    assert client.get("/api/v1/runs", params={"conversation_id": "other"}).json()["total"] == 0
    assert client.get("/api/v1/runs").json()["total"] == 1


def test_list_runs_search_covers_run_id_and_conversation_id(client, conversation):
    run_ids = [_send(client, conversation).json()["run_id"] for _ in range(3)]
    target = run_ids[1]

    # 一个搜索框同时认运行 id 与会话 id：用户手里可能是其中任意一种。
    by_run = client.get("/api/v1/runs", params={"q": target[:12]}).json()
    assert by_run["total"] == 1
    assert by_run["items"][0]["id"] == target

    by_conversation = client.get("/api/v1/runs", params={"q": conversation["id"]}).json()
    assert by_conversation["total"] == 3

    # 通配符按字面量处理：搜 `%` 不该变成「匹配所有」。
    assert client.get("/api/v1/runs", params={"q": "%"}).json()["total"] == 0
    assert client.get("/api/v1/runs", params={"q": "  "}).json()["total"] == 3


def test_list_runs_pages_without_overlap(client, conversation):
    run_ids = [_send(client, conversation).json()["run_id"] for _ in range(3)]

    first = client.get("/api/v1/runs", params={"limit": 2, "offset": 0}).json()
    second = client.get("/api/v1/runs", params={"limit": 2, "offset": 2}).json()

    assert first["total"] == second["total"] == 3
    assert len(first["items"]) == 2 and len(second["items"]) == 1
    seen = [item["id"] for item in first["items"] + second["items"]]
    assert sorted(seen) == sorted(run_ids)
    # 时间倒序，最新的一条在第一页最前面
    assert first["items"][0]["id"] == run_ids[-1]


def test_missing_run_returns_404(client):
    assert client.get("/api/v1/runs/run_does_not_exist").status_code == 404


def test_missing_run_events_returns_404(client):
    assert client.get("/api/v1/runs/run_does_not_exist/events").status_code == 404


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 201}, {"offset": -1}])
def test_runs_paging_validation(client, params):
    assert client.get("/api/v1/runs", params=params).status_code == 422


def test_me_reports_role_and_permissions(client):
    body = client.get("/api/v1/me").json()

    assert body["role"] == "admin"
    assert body["key_id"]
    assert "write:tools" in body["permissions"]

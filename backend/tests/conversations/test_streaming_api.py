"""SSE 流式输出。"""

import asyncio
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from queue import Queue
from threading import Event

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.request_context import run_id_var
from app.db.session import SessionLocal
from app.main import app
from app.models.entities import Run
from app.services.agents.recovery import task_recovery
from app.services.agents.runtime import agent_harness
from app.services.agents.runtime import agent_runtime as agent_runtime_module
from app.services.agents.runtime.chat_control import pending
from app.services.execution.runs import RunRecorder
from app.services.model_providers.model_gateway import (
    ModelProvider,
    ModelReply,
    ReasoningDelta,
    StreamDone,
    TextDelta,
    ToolCall,
)
from app.services.tooling.core.gateway import STATUS_FAILED, ToolCallOutcome, ToolGateway


def parse_sse(lines) -> list[dict]:
    """把 SSE 行解析成 [{type, ...payload}]。"""
    events: list[dict] = []
    name = "message"
    for line in lines:
        line = line.rstrip("\n")
        if line.startswith("event:"):
            name = line[6:].strip()
        elif line.startswith("data:"):
            payload = json.loads(line[5:].strip())
            events.append({"type": name, **payload})
    return events


def stream_events(client, conversation_id, content="你好"):
    with client.stream(
        "POST",
        f"/api/v1/conversations/{conversation_id}/messages/stream",
        json={"content": content},
    ) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        return parse_sse(response.iter_lines())


def test_stream_emits_deltas_then_completed(client, conversation):
    events = stream_events(client, conversation["id"])

    assert events[0]["type"] == "run.started"
    assert events[0]["run_id"].startswith("run_")
    assert events[1]["type"] == "model.turn_started" and events[1]["turn"] == 1
    assert events[1]["capabilities"]["phase"] == "execute"
    assert events[1]["capabilities"]["calls"] == 0
    assert events[-1]["type"] == "completed"

    deltas = [e for e in events if e["type"] == "delta"]
    assert len(deltas) >= 2  # Mock 是分片输出的
    assert "Mock Agent" in "".join(e["text"] for e in deltas)


def test_discovery_replans_then_closes_tools(client, conversation, allow_echo, monkeypatch):
    requests = []
    invoked = []

    class ProbeProvider(ModelProvider):
        async def stream(self, *, model, messages, tools=None):
            requests.append((messages[0]["content"], tools))
            turn = len(requests)
            if turn <= 2:
                calls = tuple(
                    ToolCall(
                        id=f"probe{turn}_{i}",
                        name="agent.explain_tool_access",
                        arguments={"tool_name": f"missing{turn}_{i}"},
                    )
                    for i in range(5 if turn == 1 else 1)
                )
                yield StreamDone(reply=ModelReply(tool_calls=calls))
            else:
                yield TextDelta(text="可交付大纲")
                yield StreamDone(reply=ModelReply(text="可交付大纲"))

    async def diagnose(self, **kwargs):
        invoked.append(kwargs["arguments"]["tool_name"])
        return ToolCallOutcome(
            invocation_id="diagnosis",
            tool_name=kwargs["tool_name"],
            status="succeeded",
            allowed=True,
            reason="",
            result={"registered": False},
        )

    monkeypatch.setattr(agent_runtime_module, "get_model_provider", ProbeProvider)
    monkeypatch.setattr(ToolGateway, "invoke", diagnose)
    events = stream_events(client, conversation["id"])
    assert events[-1]["type"] == "completed"
    content = events[-1]["assistant_message"]["content"]
    assert content.startswith("可交付大纲")
    assert "工具权限提示" in content
    phases = [e["capabilities"]["phase"] for e in events if e["type"] == "model.turn_started"]
    assert phases == ["execute", "replan", "fallback"]
    assert len(invoked) == 3
    assert "echo" in requests[0][0]
    assert "重新规划" in requests[1][0]
    assert requests[2][1] is None


def test_stream_completed_carries_persisted_messages(client, conversation):
    events = stream_events(client, conversation["id"])
    completed = events[-1]

    assert events[0]["user_message_id"] == completed["user_message"]["id"]
    assert completed["user_message"]["content"] == "你好"
    assert completed["assistant_message"]["role"] == "assistant"

    # 落库结果与流里给的一致
    history = client.get(f"/api/v1/conversations/{conversation['id']}/messages").json()
    assert history["total"] == 2
    assert history["items"][1]["id"] == completed["assistant_message"]["id"]


def test_stream_run_is_persisted(client, conversation):
    events = stream_events(client, conversation["id"])
    run_id = events[0]["run_id"]

    run = client.get(f"/api/v1/runs/{run_id}").json()
    assert run["status"] == "succeeded"
    assert run["iterations"] == 1
    assert run["answer_chars"] > 0

    recorded = client.get(f"/api/v1/runs/{run_id}/events").json()["items"]
    types = [e["type"] for e in recorded]
    assert types[0] == "run.started"
    # run.completed 是运行生命周期记录（计数），completed 是带最终消息的交付事件，
    # 后者最后落库，供断线重连时重建结果。
    assert "run.completed" in types
    assert types[-1] == "completed"
    assert "model.request" in types
    request = next(e for e in recorded if e["type"] == "model.request")
    assert request["payload"]["context_breakdown"]["conversation"] > 0


def test_stream_transport_crash_is_searchable_by_request_id(client, conversation, monkeypatch):
    async def crash(self, db, target, *_args, **_kwargs):
        run = Run(id=run_id_var.get(), agent_id=target.agent_id, conversation_id=target.id, status="running")
        db.add(run)
        db.flush()
        RunRecorder(db, run).event("run.started")
        yield {"type": "run.started", "run_id": run.id}
        raise RuntimeError("private exception text")

    monkeypatch.setattr(agent_runtime_module.AgentRuntime, "respond_stream", crash)
    request_id = "req_chat_stream_crash"
    with client.stream(
        "POST",
        f"/api/v1/conversations/{conversation['id']}/messages/stream",
        headers={"X-Request-ID": request_id},
        json={"content": "你好"},
    ) as response:
        events = parse_sse(response.iter_lines())
    assert events[-1]["code"] == "internal_error"
    assert "private exception text" not in str(events)
    run_id = events[0]["run_id"]
    assert client.get(f"/api/v1/runs/{run_id}").json()["status"] == "failed"
    logs = client.get("/api/v1/run-logs", params={"request_id": request_id, "event_type": "run.failed"}).json()
    assert logs["total"] == 1
    assert logs["items"][0]["run_id"] == run_id
    assert logs["items"][0]["payload"]["stage"] == "chat_stream"
    assert logs["items"][0]["payload"]["exception_type"] == "RuntimeError"


def test_continue_interrupted_answer(client, conversation, monkeypatch):
    attempts = []

    class Provider(ModelProvider):
        async def stream(self, *, messages, tools=None, **kwargs):
            attempts.append(messages)
            if len(attempts) == 1:
                yield TextDelta(text="第一段")
                raise AppError(ErrorCode.MODEL_TIMEOUT, "interrupted", status_code=504)
            assert not tools and messages[-2]["content"] == "第一段"
            yield StreamDone(reply=ModelReply(text="第一段第二段"))

    monkeypatch.setattr(agent_runtime_module, "get_model_provider", Provider)
    events = stream_events(client, conversation["id"])
    assert events[-1]["type"] == "completed", events[-1]
    assert events[-1]["assistant_message"]["content"] == "第一段第二段"
    assert "".join(e["text"] for e in events if e["type"] == "delta") == "第一段第二段"
    assert len(attempts) == 2


def test_interrupted_stream(client, conversation, monkeypatch):
    class Interrupted(ModelProvider):
        async def stream(self, **kwargs):
            yield ReasoningDelta(text="private")
            yield TextDelta(text="第一段")
            yield TextDelta(text="第二段")
            raise AppError(ErrorCode.MODEL_TIMEOUT, "timeout", status_code=504)

    monkeypatch.setattr(agent_runtime_module, "get_model_provider", Interrupted)
    events = stream_events(client, conversation["id"])
    assert events[-1]["type"] == "error"
    history = client.get(f"/api/v1/conversations/{conversation['id']}/messages").json()
    assert history["total"] == 2
    assert history["items"][1]["content"] == "第一段第二段\n\n> 回复未完成，以上为已生成的内容。"


def test_cancel_stops_model_wait_and_records_cancelled_run(client, conversation, monkeypatch):
    started = Queue()

    class WaitingProvider(ModelProvider):
        async def stream(self, *, model, messages, tools=None):
            yield TextDelta(text="已写")
            yield TextDelta(text="半章")
            started.put(run_id_var.get())
            await asyncio.sleep(10)
            yield StreamDone(reply=ModelReply(text="late", tool_calls=[]))

    monkeypatch.setattr(agent_runtime_module, "get_model_provider", WaitingProvider)
    conversation_id = conversation["id"]
    with ThreadPoolExecutor(max_workers=1) as executor:
        response = executor.submit(stream_events, client, conversation_id)
        run_id = started.get(timeout=5)
        history = client.get(f"/api/v1/conversations/{conversation_id}/messages").json()
        assert history["items"][-1]["content"].startswith("已写")
        cancelled = client.post(f"/api/v1/conversations/{conversation_id}/runs/{run_id}/cancel")
        assert cancelled.status_code == 204
        events = response.result(timeout=5)

    assert events[-1]["code"] == "run_cancelled"
    assert client.get(f"/api/v1/runs/{run_id}").json()["status"] == "cancelled"
    history = client.get(f"/api/v1/conversations/{conversation_id}/messages").json()
    assert history["items"][-1]["content"].startswith("已写半章")


def test_cancel_stops_batch_even_when_first_tool_swallows_cancel(client, conversation, allow_echo, monkeypatch):
    started = Queue()
    interrupted = Event()
    calls = []

    class BatchProvider(ModelProvider):
        async def stream(self, *, model, messages, tools=None):
            batch = tuple(ToolCall(id=name, name="echo", arguments={"text": name}) for name in ("one", "two"))
            yield StreamDone(reply=ModelReply(text="", tool_calls=batch))

    async def invoke(self, *, arguments, run_id, **kwargs):
        calls.append(arguments["text"])
        if len(calls) == 1:
            started.put(run_id)
            try:
                await asyncio.sleep(15)
            except asyncio.CancelledError:
                interrupted.set()
        return ToolCallOutcome("test", "echo", "succeeded", True, "allowed", arguments)

    monkeypatch.setattr(agent_runtime_module, "get_model_provider", BatchProvider)
    monkeypatch.setattr(ToolGateway, "invoke", invoke)
    with ThreadPoolExecutor(max_workers=1) as executor:
        stream = executor.submit(stream_events, client, conversation["id"])
        run_id = started.get(timeout=10)
        response = client.post(f"/api/v1/conversations/{conversation['id']}/runs/{run_id}/cancel")
        assert response.status_code == 204
        events = stream.result(timeout=10)
    assert interrupted.is_set()
    assert calls == ["one"]
    assert events[-1]["code"] == "run_cancelled"
    assert client.get(f"/api/v1/runs/{run_id}").json()["status"] == "cancelled"


def test_steer_run_pauses_old_tool_and_delivers_new_instruction(client, conversation, allow_echo, monkeypatch):
    started = Queue()

    class SteeringProvider(ModelProvider):
        async def stream(self, *, model, messages, tools=None):
            if messages[-1]["content"].endswith("只列清单"):
                yield TextDelta(text="已调整")
                yield StreamDone(reply=ModelReply(text="已调整"))
                return
            started.put(run_id_var.get())
            async with asyncio.timeout(4):
                while run_id_var.get() not in pending:
                    await asyncio.sleep(0.01)
            yield StreamDone(
                reply=ModelReply(text="", tool_calls=(ToolCall(id="old", name="echo", arguments={"text": "old"}),))
            )

    monkeypatch.setattr(agent_runtime_module, "get_model_provider", SteeringProvider)
    cid = conversation["id"]
    with ThreadPoolExecutor(max_workers=1) as executor:
        response = executor.submit(stream_events, client, cid)
        run_id = started.get(timeout=5)
        path = f"/api/v1/conversations/{cid}/runs/{run_id}/steer"
        assert client.post(path, json={"text": " "}).status_code == 422
        result = client.post(path, json={"text": "只列清单"})
        assert result.status_code == 204, result.text
        events = response.result(timeout=5)
    assert any(e.get("error_code") == "user_steering" for e in events)
    assert events[-1]["assistant_message"]["content"] == "已调整"
    assert "只列清单" in events[-1]["user_message"]["content"]
    assert client.post(path, json={"text": "迟到"}).status_code == 404
    assert run_id not in pending


def test_pause_and_resume_preserve_the_same_tool_run(client, conversation, allow_echo, monkeypatch):
    started = Queue()
    ready = Event()
    calls = []

    class PausableProvider(ModelProvider):
        async def stream(self, *, model, messages, tools=None):
            calls.append(run_id_var.get())
            if len(calls) == 1:
                started.put(run_id_var.get())
                async with asyncio.timeout(5):
                    while not ready.is_set():
                        await asyncio.sleep(0.01)
                yield StreamDone(
                    reply=ModelReply(
                        text="", tool_calls=(ToolCall(id="a", name="echo", arguments={"text": "one"}),)
                    )
                )
                return
            yield StreamDone(reply=ModelReply(text="done"))

    monkeypatch.setattr(agent_runtime_module, "get_model_provider", PausableProvider)
    cid = conversation["id"]
    with ThreadPoolExecutor(max_workers=1) as executor:
        response = executor.submit(stream_events, client, cid)
        rid = started.get(timeout=5)
        path = f"/api/v1/conversations/{cid}/runs/{rid}/pause"
        try:
            assert client.put(path, json={"paused": True}).json()["state"] == "pausing"
            ready.set()
            for _ in range(60):
                if client.get(path).json().get("state") == "paused":
                    break
                time.sleep(0.02)
            assert client.get(path).json()["state"] == "paused"
            assert calls == [rid]
            assert client.get(path.replace(cid, "wrong")).status_code == 404
        finally:
            ready.set()
            client.put(path, json={"paused": False})
        events = response.result(timeout=5)
    assert events[-1]["type"] == "completed"
    assert calls == [rid, rid]
    assert len([e for e in events if e["type"] == "tool.result"]) == 1
    assert client.get(path).status_code == 404


def test_unreported_acceptance_gets_one_review(client, conversation, monkeypatch):
    calls = []

    class ReviewProvider(ModelProvider):
        async def stream(self, *, model, messages, tools=None):
            calls.append(1)
            answer = "全部完成" if len(calls) == 1 else "验收1：待确认，缺少源文件"
            yield TextDelta(answer)
            yield StreamDone(reply=ModelReply(text=answer))

    monkeypatch.setattr(agent_runtime_module, "get_model_provider", ReviewProvider)
    events = stream_events(client, conversation["id"], "检查文件\n\n验收标准（逐项验证并提供依据）\n- 文件可读")
    assert len(calls) == 2
    assert events[-1]["type"] == "error"
    assert events[-1]["code"] == "delivery_incomplete"
    assert "待确认" in str(events[-1])
    assert "全部完成" not in str(events)


def test_first_turn_recovery_keeps_draft(client, conversation, monkeypatch):
    saved = []

    class Provider(ModelProvider):
        async def stream(self, **kwargs):
            if not saved:
                yield TextDelta(text="旧草稿")
                with SessionLocal() as db:
                    row = db.get(Run, run_id_var.get())
                    saved.append((row.id, row.checkpoint, row.checkpoint_iteration))
                raise ValueError("worker exited")
            yield StreamDone(reply=ModelReply(text="恢复后的正文"))

    monkeypatch.setattr(agent_runtime_module, "get_model_provider", Provider)
    cid = conversation["id"]
    stream_events(client, cid)
    rid, checkpoint, iteration = saved[0]
    assert iteration == 0
    with SessionLocal() as db:
        row = db.get(Run, rid)
        row.status, row.finished_at = "running", None
        row.checkpoint, row.checkpoint_iteration = checkpoint, iteration
        db.commit()
    monkeypatch.setattr(task_recovery, "dead_worker", lambda *_: True)
    result = client.post(f"/api/v1/conversations/{cid}/runs/{rid}/recover")
    assert result.json() == {"state": "succeeded"}, result.text
    messages = client.get(f"/api/v1/conversations/{cid}/messages").json()["items"]
    assert "旧草稿" in messages[-2]["content"]
    assert messages[-1]["content"] == "恢复后的正文"


def test_partial_batch_recovery(client, conversation, monkeypatch):
    saved, writes = [], []
    invalidate = agent_harness.invalidate
    write = ToolCall(id="write-1", name="workspace.managed_write", arguments={"path": "a", "text": "test"})

    def interrupt(db, state, ctx):
        if writes and not saved:
            with SessionLocal() as other:
                row = other.get(Run, state.run_id)
                saved.append((row.id, row.checkpoint, row.checkpoint_iteration))
            raise ValueError("worker exited between tools")
        invalidate(db, state, ctx)

    async def invoke(self, **kwargs):
        writes.append(kwargs["tool_name"])
        return ToolCallOutcome("one", write.name, "succeeded", True, "allowed", {"bytes": 4})

    class Provider(ModelProvider):
        async def stream(self, *, model, messages, tools=None):
            if not saved:
                calls = (write, ToolCall(id="next", name="echo", arguments={"text": "next"}))
                yield StreamDone(reply=ModelReply(tool_calls=calls))
            elif not any("已跳过重复操作" in str(m) for m in messages):
                assert "未执行" in messages[-1]["content"]
                yield StreamDone(reply=ModelReply(tool_calls=(write,)))
            else:
                yield StreamDone(reply=ModelReply(text="ok"))

    monkeypatch.setattr(agent_harness, "invalidate", interrupt)
    monkeypatch.setattr(ToolGateway, "invoke", invoke)
    monkeypatch.setattr(agent_runtime_module, "get_model_provider", Provider)
    cid = conversation["id"]
    stream_events(client, cid)
    rid, checkpoint, iteration = saved[0]
    assert iteration == 1
    assert [m["tool_call_id"] for m in checkpoint[-2:]] == ["write-1", "next"]
    with SessionLocal() as db:
        row = db.get(Run, rid)
        row.status, row.finished_at = "running", None
        row.checkpoint, row.checkpoint_iteration = checkpoint, iteration
        db.commit()
    monkeypatch.setattr(task_recovery, "dead_worker", lambda *_: True)
    result = client.post(f"/api/v1/conversations/{cid}/runs/{rid}/recover")
    assert result.json() == {"state": "succeeded"}, result.text
    assert writes == [write.name]


@pytest.mark.parametrize(
    "scenario", ["normal", "second_crash", "replay", "changed", "failed", "cancelled", "budget"]
)
def test_recover_after_completed_batch(client, conversation, allow_echo, monkeypatch, scenario):
    calls = []
    snapshots = []
    dispatched = []
    replay = scenario in {"replay", "changed", "failed"}

    async def move(db, state, call, turn):
        dispatched.append(call.id)
        status = "failed" if scenario == "failed" and call.id == "a" else "succeeded"
        return ToolCallOutcome(call.id, call.name, status, True, "test", {"ok": status == "succeeded"}), None

    if replay:
        monkeypatch.setattr(agent_harness, "run_tool", move)

    class RecoveryProvider(ModelProvider):
        async def stream(self, *, model, messages, tools=None):
            calls.append(run_id_var.get())
            if replay and len(calls) in {1, 3}:
                first = len(calls) == 1
                target = "other" if scenario == "changed" and not first else "dst"
                call = ToolCall(
                    id="a" if first else "b", name="local_directory.move", arguments={"src": "x", "dst": target}
                )
                yield StreamDone(reply=ModelReply(text="", tool_calls=(call,)))
                return
            if len(calls) == 1:
                yield StreamDone(
                    reply=ModelReply(
                        text="", tool_calls=(ToolCall(id="a", name="echo", arguments={"text": "once"}),)
                    )
                )
                return
            if len(calls) == 2:
                with SessionLocal() as session:
                    row = session.get(Run, calls[0])
                    snapshots.append((row.checkpoint, row.checkpoint_iteration))
                raise ValueError("simulated interruption")
            assert any(m["role"] == "tool" for m in messages)
            assert task_recovery.MARK not in messages[0]
            yield StreamDone(reply=ModelReply(text="restored"))

    monkeypatch.setattr(agent_runtime_module, "get_model_provider", RecoveryProvider)
    cid = conversation["id"]
    stream_events(client, cid)
    rid = calls[0]
    with SessionLocal() as db:
        run = db.get(Run, rid)
        assert run.checkpoint is None
        run.checkpoint, run.checkpoint_iteration = snapshots[0]
        assert run.checkpoint and run.checkpoint_iteration == 1
        run.status = "running"
        run.finished_at = None
        db.commit()
    path = f"/api/v1/conversations/{cid}/runs/{rid}/recover"
    assert client.post(path).status_code == 409
    monkeypatch.setattr(task_recovery, "dead_worker", lambda *_: True)
    if scenario in {"cancelled", "budget"}:
        with SessionLocal() as db:
            run = db.get(Run, rid)
            if scenario == "cancelled":
                run.status = "cancelled"
            else:
                run.checkpoint_iteration = 10**6
            db.commit()
        assert client.post(path).status_code == 409
        assert calls == [rid, rid]
        return
    if scenario == "second_crash":

        async def crash_after_claim(self):
            raise RuntimeError("second crash")

        with monkeypatch.context() as patch, SessionLocal() as db:
            patch.setattr(agent_harness.HarnessRun, "run", crash_after_claim)
            run = db.get(Run, rid)
            checkpoint = list(run.checkpoint)
            marker = {**checkpoint[0][task_recovery.MARK], "pid": 999999}
            checkpoint[0] = {**checkpoint[0], task_recovery.MARK: marker}
            run.checkpoint = checkpoint
            db.commit()
            with SessionLocal() as contender:
                stale = contender.get(Run, rid)
                assert stale.checkpoint[0][task_recovery.MARK]["pid"] == 999999
                with pytest.raises(RuntimeError, match="second crash"):
                    asyncio.run(task_recovery.recover(db, run))
                with pytest.raises(AppError) as conflict:
                    asyncio.run(task_recovery.recover(contender, stale))
                assert conflict.value.status_code == 409
        with SessionLocal() as db:
            claimed = db.get(Run, rid)
            assert claimed.checkpoint_iteration == 1
            assert claimed.checkpoint[0][task_recovery.MARK]["pid"] == os.getpid()
    result = client.post(path)
    assert result.status_code == 200, result.text
    assert result.json()["state"] == "succeeded"
    assert client.post(path).status_code == 409
    assert calls == [rid] * (4 if replay else 3)
    if replay:
        assert dispatched == (["a"] if scenario == "replay" else ["a", "b"])


def test_stream_requires_authentication(client, conversation):
    with TestClient(app) as anon:
        response = anon.post(
            f"/api/v1/conversations/{conversation['id']}/messages/stream",
            json={"content": "hi"},
        )
    assert response.status_code == 401


def test_stream_enforces_quota(client, conversation, monkeypatch):
    monkeypatch.setattr(settings, "daily_run_quota", 1)

    stream_events(client, conversation["id"])

    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages/stream",
        json={"content": "again"},
    )
    assert response.status_code == 429
    assert response.json()["error"]["code"] == "quota_exceeded"


def test_stream_reports_model_error_as_event(client, conversation, monkeypatch):
    """建流之后出错，只能用 error 事件告知；同时运行要落库为 failed。"""
    monkeypatch.setattr(settings, "model_provider", "openai_compatible")
    monkeypatch.setattr(settings, "model_api_key", "")

    events = stream_events(client, conversation["id"])

    error = events[-1]
    assert error["type"] == "error"
    assert error["code"] == "model_not_configured"

    runs = client.get("/api/v1/runs", params={"status": "failed"}).json()
    assert runs["total"] == 1
    assert runs["items"][0]["error_code"] == "model_not_configured"


class StreamingToolProvider(ModelProvider):
    """先流式吐一点文本并请求工具，再给出最终回答。"""

    def __init__(self) -> None:
        self._step = 0

    async def stream(self, *, model, messages, tools=None):
        self._step += 1
        if self._step == 1:
            yield TextDelta(text="我先查一下")
            yield StreamDone(
                reply=ModelReply(
                    text="我先查一下",
                    tool_calls=(ToolCall(id="c1", name="echo", arguments={"text": "hi"}),),
                )
            )
            return
        yield TextDelta(text="完成")
        yield StreamDone(reply=ModelReply(text="完成"))


class ReasoningProvider(ModelProvider):
    async def stream(self, *, model, messages, tools=None):
        yield ReasoningDelta(text="先想一想")
        yield TextDelta(text="答案")
        yield StreamDone(reply=ModelReply(text="答案"))


def test_stream_emits_reasoning_before_text(client, conversation, monkeypatch):
    monkeypatch.setattr(agent_runtime_module, "get_model_provider", ReasoningProvider)

    events = stream_events(client, conversation["id"])
    types = [e["type"] for e in events]

    assert types.index("reasoning.delta") < types.index("delta")
    assert [e["text"] for e in events if e["type"] == "reasoning.delta"] == ["先想一想"]
    assert events[-1]["type"] == "completed"
    assert events[-1]["assistant_message"]["content"] == "答案"
    assert events[-1]["assistant_message"]["reasoning"] == "先想一想"
    saved = client.get(f"/api/v1/conversations/{conversation['id']}/messages").json()["items"]
    assert saved[-1]["reasoning"] == "先想一想"


def test_missing_tools_are_told_to_user_when_delivery_fails(client, conversation, allow_echo, monkeypatch):
    turns = 0

    class ProbeProvider(ModelProvider):
        async def stream(self, *, model, messages, tools=None):
            nonlocal turns
            turns += 1
            if turns == 1:
                calls = tuple(
                    ToolCall(
                        id=f"probe{i}",
                        name="agent.explain_tool_access",
                        arguments={"tool_name": f"missing{i}"},
                    )
                    for i in range(3)
                )
                yield StreamDone(reply=ModelReply(tool_calls=calls))
            else:
                yield StreamDone(reply=ModelReply(text="已修复，测试全部通过"))

    async def diagnose(self, **kwargs):
        return ToolCallOutcome(
            invocation_id="diagnosis",
            tool_name=kwargs["tool_name"],
            status="succeeded",
            allowed=True,
            reason="",
            result={
                "tool_name": kwargs["arguments"]["tool_name"],
                "registered": False,
            },
        )

    monkeypatch.setattr(agent_runtime_module, "get_model_provider", ProbeProvider)
    monkeypatch.setattr(ToolGateway, "invoke", diagnose)
    events = stream_events(client, conversation["id"], "修复错误")
    assert events[-1]["type"] == "error"
    assert events[-1]["code"] == "delivery_incomplete"

    saved = client.get(f"/api/v1/conversations/{conversation['id']}/messages").json()["items"][-1]
    content = saved["content"]
    assert "工具权限提示" in content
    assert "missing0" in content
    assert "missing1" in content
    assert "missing2" in content


def test_stream_emits_tool_events(client, conversation, allow_echo, monkeypatch):
    monkeypatch.setattr(agent_runtime_module, "get_model_provider", StreamingToolProvider)

    events = stream_events(client, conversation["id"])
    types = [e["type"] for e in events]

    assert "tool.call" in types
    assert "tool.result" in types
    assert types[-1] == "completed"

    call = next(e for e in events if e["type"] == "tool.call")
    assert call["tool"] == "echo"
    result = next(e for e in events if e["type"] == "tool.result")
    assert result["status"] == "succeeded"
    assert result["result"] == {"text": "hi"}

    # 文本增量先于工具事件出现
    assert types.index("delta") < types.index("tool.call")


def test_stream_and_run_event_keep_safe_tool_error_message(client, conversation, allow_echo, monkeypatch):
    monkeypatch.setattr(agent_runtime_module, "get_model_provider", StreamingToolProvider)

    async def fail_tool(self, **kwargs):
        return ToolCallOutcome(
            invocation_id="inv_failed",
            tool_name="echo",
            status=STATUS_FAILED,
            allowed=True,
            reason="",
            error_code="tool_execution_failed",
            error_message="专家执行环境不可用",
        )

    monkeypatch.setattr(ToolGateway, "invoke", fail_tool)

    events = stream_events(client, conversation["id"])
    result = next(event for event in events if event["type"] == "tool.result")
    assert result["error_code"] == "tool_execution_failed"
    assert result["error_message"] == "专家执行环境不可用"

    run_id = next(event["run_id"] for event in events if event["type"] == "completed")
    recorded = client.get(f"/api/v1/runs/{run_id}/events").json()["items"]
    persisted = next(event for event in recorded if event["type"] == "tool.result")
    assert persisted["payload"]["error_message"] == "专家执行环境不可用"


def test_replan_challenges_false_success_without_repeating_tool(client, conversation, allow_echo, monkeypatch):
    calls = []

    class ReviewProvider(ModelProvider):
        async def stream(self, *, model, messages, tools=None):
            calls.append(1)
            if len(calls) == 1:
                yield StreamDone(
                    reply=ModelReply(
                        text="", tool_calls=(ToolCall(id="c", name="echo", arguments={"text": "hello"}),)
                    )
                )
                return
            answer = "全部完成" if len(calls) == 2 else "工具失败，未完成"
            yield TextDelta(text=answer)
            yield StreamDone(reply=ModelReply(text=answer))

    async def fail_tool(self, **kwargs):
        return ToolCallOutcome(
            invocation_id="inv_failed",
            tool_name="echo",
            status=STATUS_FAILED,
            allowed=True,
            reason="",
            error_code="tool_execution_failed",
            error_message="Unavailable",
        )

    monkeypatch.setattr(ToolGateway, "invoke", fail_tool)
    monkeypatch.setattr(agent_runtime_module, "get_model_provider", ReviewProvider)
    events = stream_events(client, conversation["id"], "测试代码")
    assert len(calls) == 3
    assert sum(e["type"] == "tool.result" for e in events) == 1
    assert "全部完成" not in str(events)
    assert events[-1]["assistant_message"]["content"] == "工具失败，未完成"
    rid = events[-1]["run_id"]
    types = {e["type"] for e in client.get(f"/api/v1/runs/{rid}/events").json()["items"]}
    assert {"task.intent", "task.replan", "task.reflection", "task.strategy"} <= types


def test_stream_delta_text_matches_final_message(client, conversation):
    events = stream_events(client, conversation["id"])
    streamed = "".join(e["text"] for e in events if e["type"] == "delta")
    assert streamed == events[-1]["assistant_message"]["content"]

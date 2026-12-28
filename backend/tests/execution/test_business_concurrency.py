"""业务并发：同一份数据被两条路径同时碰到时，系统必须给出确定结果。

这三组对应三类真实事故：

* 断点被两个 worker 同时领取 → 只能有一个接管，另一个必须明确失败，
  而不是把对方的进度覆盖掉。
* 同一会话被同时发起两次流式运行 → 消息历史与两条事件流不能互相污染。
* 同一个有副作用的工具被并发请求 → 幂等只生效一次。

并发用例本身就是新的不稳定源，所以这里的写法有两条硬规矩：
**用 barrier 同步起跑**，不用 sleep 猜时序；**每个线程独立开数据库会话**，
不用共享 Session（共享 Session 的写入会互相看不见，测出来的是假象）。
"""

from __future__ import annotations

import asyncio
import contextlib
import socket
import threading
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.errors import AppError
from app.db.session import SessionLocal
from app.models.entities import Run, RunEvent, ToolInvocation, ToolReceipt
from app.services.agents.recovery.task_recovery import MARK, recover
from app.services.agents.runtime import agent_runtime as agent_runtime_module
from app.services.model_providers.model_gateway import (
    ModelProvider,
    ModelReply,
    StreamDone,
    StreamEvent,
    TextDelta,
)
from app.services.tooling.core.receipts import reserve
from tests.fixtures.checkpoint_run import (
    capture_checkpoint,
    install_recovery_provider,
    restore_running,
)
from tests.fixtures.crash_process import await_ready, dead_pid, kill_now, start_child
from tests.fixtures.streaming import stream_events


def _stop(proc) -> None:
    with contextlib.suppress(Exception):
        proc.kill()
    with contextlib.suppress(Exception):
        proc.wait(timeout=10)


def test_a_stale_claimant_cannot_take_over_a_checkpoint_someone_else_claimed(
    client,
    conversation,
    monkeypatch,
):
    """断点只能被领取一次：拿着旧快照来抢的 worker 必须被明确拒绝。"""

    run_id, checkpoint, iteration = capture_checkpoint(client, conversation, monkeypatch)
    # 原来的 worker 已经没了：把断点里的 owner 换成一个确定已死的 PID。
    host = socket.gethostname()
    checkpoint[0][MARK]["pid"] = dead_pid(host)
    restore_running(run_id, checkpoint, iteration)
    install_recovery_provider(monkeypatch)

    # 竞态的起点：先读到一份快照（断点还归那个已经死掉的 worker）。
    db = SessionLocal()
    stale = db.get(Run, run_id)
    assert stale is not None
    assert stale.checkpoint_iteration == iteration

    # 另一个 worker 抢先领走了这个断点（然后它自己也没撑住）。
    proc = start_child({"run_id": run_id, "mode": "claim"})
    try:
        ready = await_ready(proc)
        child_pid = int(ready["pid"])
        kill_now(proc, child_pid)
    finally:
        _stop(proc)

    # 拿着旧快照去抢：必须被明确拒绝，而不是把对方的进度覆盖掉。
    try:
        with pytest.raises(AppError) as excinfo:
            asyncio.run(recover(db, stale))
    finally:
        db.close()
    assert excinfo.value.status_code == 409, excinfo.value

    # 拒绝之后，断点必须还是原来那个 owner 的，不能被这次失败的领取改写。
    with SessionLocal() as fresh:
        row = fresh.get(Run, run_id)
        assert row is not None
        assert row.checkpoint is not None
        assert row.checkpoint[0][MARK]["pid"] == child_pid
        assert row.checkpoint_iteration == iteration
        assert row.status == "running"


def test_two_concurrent_streams_on_one_conversation_keep_history_consistent(
    client,
    conversation,
    monkeypatch,
):
    """同一会话上并发跑两次流：消息不能串、事件序号不能撞。"""

    outputs: list[str] = []
    lock = threading.Lock()
    counter = {"n": 0}

    class DistinctProvider(ModelProvider):
        async def stream(
            self,
            *,
            model: str,
            messages: list[dict[str, Any]],
            tools: list[dict[str, Any]] | None = None,
        ) -> AsyncIterator[StreamEvent]:
            with lock:
                counter["n"] += 1
                index = counter["n"]
            text = f"回答-{index}"
            with lock:
                outputs.append(text)
            yield TextDelta(text=text)
            yield StreamDone(reply=ModelReply(text=text))

    monkeypatch.setattr(agent_runtime_module, "get_model_provider", DistinctProvider)
    conversation_id = conversation["id"]
    barrier = threading.Barrier(2)

    def run_stream(content: str) -> list[dict[str, Any]]:
        barrier.wait(timeout=30)
        return stream_events(client, conversation_id, content)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(run_stream, content) for content in ("甲", "乙")]
        streams = [future.result(timeout=90) for future in futures]

    run_ids = {str(events[0]["run_id"]) for events in streams}
    assert len(run_ids) == 2, f"两个并发流应当是两个不同的运行，实际 {run_ids}"
    for events in streams:
        assert events[-1]["type"] == "completed", events[-1]

    history = client.get(f"/api/v1/conversations/{conversation_id}/messages").json()["items"]
    roles = [str(item["role"]) for item in history]
    assert roles.count("user") == 2, roles
    assert roles.count("assistant") == 2, roles
    answers = [str(item["content"]) for item in history if item["role"] == "assistant"]
    assert len(set(answers)) == 2, f"两个并发流的回答串在一起了：{answers}"
    assert all(answer in outputs for answer in answers), (answers, outputs)

    # 每个运行自己的事件序号不能重复——并发写同一会话最容易在这里撞车。
    for run_id in run_ids:
        with SessionLocal() as db:
            seqs = [row.seq for row in db.query(RunEvent).filter(RunEvent.run_id == run_id).all()]
        assert len(seqs) == len(set(seqs)), f"run {run_id} 的事件序号撞了：{sorted(seqs)}"


def test_concurrent_identical_effect_reserves_exactly_one_receipt(client, agent, conversation):
    """同一个副作用被多个会话并发请求：只许有一个进入执行态。"""

    tool = SimpleNamespace(execution_type="mcp", read_only=False)
    workers = 8
    barrier = threading.Barrier(workers)
    outcomes: list[str] = []
    lock = threading.Lock()

    def attempt() -> None:
        with SessionLocal() as db:
            invocation = ToolInvocation(
                run_id="run_concurrency_probe",
                agent_id=agent["id"],
                conversation_id=conversation["id"],
                tool_name="workspace.managed_write",
                arguments={"path": "note.txt", "text": "一次"},
                status="denied",
            )
            db.add(invocation)
            db.commit()
            invocation_id = invocation.id
        barrier.wait(timeout=30)
        with SessionLocal() as db:
            row = db.get(ToolInvocation, invocation_id)
            assert row is not None
            try:
                receipt, original = reserve(db, row, tool)
            except AppError as exc:
                with lock:
                    outcomes.append(f"rejected:{exc.status_code}")
                return
            with lock:
                outcomes.append("reserved" if receipt is not None else f"replayed:{original.id}")

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(attempt) for _ in range(workers)]
        for future in futures:
            future.result(timeout=90)

    assert sorted(outcomes) == ["rejected:409"] * (workers - 1) + ["reserved"], outcomes

    with SessionLocal() as db:
        receipts = db.query(ToolReceipt).all()
        running = db.query(ToolInvocation).filter(ToolInvocation.status == "running").all()
    assert len(receipts) == 1, f"只该留下一张回执，实际 {len(receipts)}"
    assert len(running) == 1, f"只该有一次调用进入执行态，实际 {len(running)}"

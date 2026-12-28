import asyncio
import json
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.db.session import SessionLocal
from app.models.entities import ExecutorJob, ToolDefinition, ToolReceipt
from app.services.agents.collaboration import subagents
from app.services.execution import executor_client, executor_jobs
from app.services.tooling.core import gateway
from app.services.usage_reporting.hard_budget import BudgetAccount, budget_scope, reserve_hard_budget


def test_nested_budget_reservations_and_concurrent_settlement(monkeypatch):
    monkeypatch.setattr(settings, "redis_url", "")
    parent = BudgetAccount("team", "parent", token_limit=100)
    child = BudgetAccount("batch", "child", token_limit=200)
    barrier = threading.Barrier(8)

    def reserve():
        with budget_scope([parent]), budget_scope([child, child]):
            barrier.wait(timeout=10)
            try:
                return reserve_hard_budget(model="test", input_tokens=20, output_tokens=30)
            except AppError as exc:
                assert exc.status_code == 429
                return None

    with ThreadPoolExecutor(max_workers=8) as pool:
        holds = [item for item in (f.result() for f in [pool.submit(reserve) for _ in range(8)]) if item]
        assert len(holds) == 2
        assert child.held_tokens == parent.held_tokens == 100
        list(pool.map(lambda _: holds[0].settle(actual_tokens=30, actual_cost_micros=1), range(8)))
        holds[1].release()
    assert child.held_tokens == parent.held_tokens == 0
    assert child.consumed_tokens == parent.consumed_tokens == 30
    assert child.consumed_cost_micros == parent.consumed_cost_micros == 1


def test_parent_cancels_running_and_queued_children(client, monkeypatch):
    started, stopped = [], []

    async def scenario():
        ready = asyncio.Event()

        async def child(db, *, arguments, parent_run_id):
            started.append(arguments["task"])
            ready.set()
            try:
                await asyncio.Event().wait()
            finally:
                await asyncio.sleep(0)
                stopped.append(arguments["task"])

        monkeypatch.setattr(subagents, "run_subagent", child)
        tasks = [{"agent_id": "child", "task": str(i), "max_expert_runs": 1} for i in range(3)]
        with SessionLocal() as db:
            parent = asyncio.create_task(
                subagents.run_subagent_batch(
                    db, arguments={"tasks": tasks, "max_concurrency": 1}, parent_run_id="parent"
                )
            )
            await asyncio.wait_for(ready.wait(), 5)
            parent.cancel()
            with pytest.raises(asyncio.CancelledError):
                await parent
            assert started == stopped == ["0"]

    asyncio.run(scenario())


@pytest.mark.parametrize("cancel_first", [True, False])
def test_job_terminal_race(client, cancel_first):
    with SessionLocal() as db:
        stale = executor_jobs.enqueue(db, {})
        ident = stale.id
        assert executor_jobs._claim(ident, "default", "owner")
        if cancel_first:
            assert executor_jobs.request_cancel(db, stale).status == executor_jobs.CANCEL_REQUESTED
        executor_jobs._finish(ident, "default", "owner", status="succeeded", result={"value": 1})
        if not cancel_first:
            executor_jobs.request_cancel(db, stale)
        final = db.get(ExecutorJob, ident, populate_existing=True)
        assert final.status == ("cancelled" if cancel_first else "succeeded")
        assert final.result == (None if cancel_first else {"value": 1})
        assert not final.owner and final.finished_at


def test_executor_process_is_reaped_on_cancel(monkeypatch):
    async def scenario():
        ready = asyncio.Event()
        processes = []
        spawn = asyncio.create_subprocess_exec

        async def track(*args, **kwargs):
            process = await spawn(*args, **kwargs)
            if args[0] == sys.executable:
                processes.append(process)
                ready.set()
            return process

        monkeypatch.setattr(asyncio, "create_subprocess_exec", track)
        command = [sys.executable, "-c", "import time; time.sleep(60)"]
        monkeypatch.setattr(executor_client, "_executor_command", lambda: command)
        task = asyncio.create_task(executor_client.ExecutorClient()._invoke({}, 60))
        await asyncio.wait_for(ready.wait(), 5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 8)
        assert processes[0].returncode is not None

    asyncio.run(scenario())


@pytest.fixture
def remote(agent, allow_echo, client):
    with SessionLocal() as db:
        tool = db.scalar(select(ToolDefinition).where(ToolDefinition.name == "echo"))
        tool.execution_type = "mcp"
        tool.config = {"server": "tickets", "tool": "create"}
        tool.read_only = False
        schema = {"type": "object", "properties": {"key": {"type": "string"}}}
        tool.input_schema = {**schema, "x-prism-idempotency-key": "key", "x-prism-status-tool": "ticket.status"}
        db.add(
            ToolDefinition(
                name="ticket.status",
                execution_type="mcp",
                read_only=True,
                input_schema=schema,
                config={"server": "tickets", "tool": "status"},
            )
        )
        db.commit()
    response = client.post(
        "/api/v1/policy-rules",
        json={
            "agent_id": agent["id"],
            "tool_name": "ticket.status",
            "effect": "allow",
            "priority": 100,
        },
    )
    assert response.status_code == 201

    def invoke(run, **args):
        with SessionLocal() as db:
            return asyncio.run(
                gateway.ToolGateway(db).invoke(
                    run_id=run,
                    agent_id=agent["id"],
                    tool_name="echo",
                    arguments=args,
                )
            )

    return invoke


def test_cross_run_replay_and_payload_conflict(remote, monkeypatch):
    execute = AsyncMock(return_value={"text": "ticket #4"})
    monkeypatch.setattr(gateway, "execute_tool", execute)
    assert remote("a", key="k", title="x").status == "succeeded"
    assert remote("b", key="k", title="x").result == {"text": "ticket #4"}
    assert remote("c", key="k", title="y").error_code == ErrorCode.CONFLICT
    assert remote("d", title="x").error_code == ErrorCode.VALIDATION_ERROR
    assert remote("e", key="other", title="x").status == "succeeded"
    assert execute.await_count == 2


@pytest.mark.parametrize("guard", ["different_server", "writable", "requires_approval", "disabled"])
def test_unsafe_status_probe_is_never_dispatched(remote, monkeypatch, guard):
    with SessionLocal() as db:
        probe = db.scalar(select(ToolDefinition).where(ToolDefinition.name == "ticket.status"))
        if guard == "different_server":
            probe.config = {"server": "unrelated", "tool": "status"}
        elif guard == "writable":
            probe.read_only = False
        elif guard == "requires_approval":
            probe.requires_approval = True
        else:
            probe.enabled = False
        db.commit()
    execute = AsyncMock(side_effect=TimeoutError())
    monkeypatch.setattr(gateway, "execute_tool", execute)
    assert remote("first", key="k").error_code == ErrorCode.TOOL_TIMEOUT
    assert remote("retry", key="k").error_code == ErrorCode.CONFLICT
    execute.assert_awaited_once()


def test_running_executor_releases_workspace_when_cancel_is_swallowed(client, monkeypatch, tmp_path):
    workspace = tmp_path / "owned"
    workspace.mkdir()
    with SessionLocal() as db:
        job_id = executor_jobs.enqueue(db, {}).id

    async def run(self, **kwargs):
        with SessionLocal() as db:
            executor_jobs.request_cancel(db, db.get(ExecutorJob, job_id))
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            return type("LateResult", (), {"workspace_dir": workspace})()

    monkeypatch.setattr(executor_jobs.ExecutorClient, "run", run)
    monkeypatch.setattr(settings, "executor_job_heartbeat_seconds", 0.5)
    asyncio.run(executor_jobs.process_job(job_id, "default", "runner"))
    with SessionLocal() as db:
        assert db.get(ExecutorJob, job_id).status == executor_jobs.CANCELLED
    assert not workspace.exists()


@pytest.mark.parametrize("reply", ["match", "mismatch", "offline", "pending"])
def test_lost_reply_checks_only_correlated_evidence(remote, monkeypatch, reply):
    calls = []

    async def execute(tool, args, **kwargs):
        calls.append(tool.name)
        if tool.name == "echo" or reply == "offline":
            raise TimeoutError
        assert args == {"key": "k"}
        return {
            "text": json.dumps(
                {
                    "key": "other" if reply == "mismatch" else "k",
                    "status": "pending" if reply == "pending" else "succeeded",
                }
            )
        }

    monkeypatch.setattr(gateway, "execute_tool", execute)
    first = remote("a", key="k", title="x")
    assert first.status == "failed"
    assert remote("b", key="k", title="x").error_code == ErrorCode.CONFLICT
    assert calls == ["echo", "ticket.status"]
    with SessionLocal() as db:
        receipt = db.scalar(select(ToolReceipt).where(ToolReceipt.invocation_id == first.invocation_id))
        assert receipt.review == ("applied" if reply == "match" else None)

import asyncio
import json
from types import SimpleNamespace

from app.core.request_context import run_id_var
from app.db.session import SessionLocal
from app.models.entities import Agent, Run, ToolInvocation
from app.services.agents.collaboration.subagents import _aggregate_batch_results, run_subagent
from app.services.agents.recovery import task_recovery
from app.services.agents.runtime import agent_runtime
from app.services.agents.runtime.agent_harness import HarnessRun
from tests.fixtures.checkpoint_run import capture_timeout_checkpoint, restore_running


def test_checkpoint_preserves_replan_and_elapsed(monkeypatch):
    clock = SimpleNamespace(monotonic=lambda: 100, time=lambda: 500)
    monkeypatch.setattr(task_recovery, "time", clock)
    plan = {
        "started_at": 80,
        "repair_rounds": 2,
        "stages": [{"status": "passed"}, {"status": "repair", "recovery": {"revision": 2}}],
    }
    saved = task_recovery._goal_boundary({"goal_plan": plan})
    plan["stages"].clear()
    clock.monotonic = lambda: 40
    clock.time = lambda: 510
    data = {}
    task_recovery._restore_goal(data, json.loads(json.dumps(saved)))
    assert data["goal_resumed"]
    restored = data["goal_plan"]
    assert restored["started_at"] == 10
    assert restored["repair_rounds"] == 2
    assert restored["stages"][1]["recovery"]["revision"] == 2
    assert restored["stages"][0]["status"] == "passed"


def test_arbitration_requires_independent_and_complete_review():
    def item(index, answer):
        return {
            "status": "succeeded",
            "index": index,
            "result": {"answer": answer, "agent_id": answer, "quality": {"accepted": True}},
        }

    rows = [item(0, "a"), item(1, "b")]
    assert _aggregate_batch_results(rows, "review")["answer"] is None
    checked = rows[1]["result"]
    checked.update(
        reviewer_agent_id="a",
        review_run_id="review",
        result={"claims": [{"claim": "b", "evidence": ["source"]}]},
        review={
            "verdict": "approved",
            "evidence_checks": [{"claim": "b", "supported": True, "reason": "matches"}],
        },
    )
    assert _aggregate_batch_results(rows, "consensus")["answer"] is None
    checked["reviewer_agent_id"] = "third"
    assert _aggregate_batch_results(rows, "consensus")["answer"] == "b"
    assert _aggregate_batch_results(rows, "review")["status"] == "arbitrated"
    checked["review"]["evidence_checks"][0]["supported"] = False
    assert _aggregate_batch_results(rows, "review")["answer"] is None


def test_route_and_switch_once(agent, monkeypatch):
    calls = []

    async def respond(self, db, conversation, message, *, parent_run_id):
        calls.append(conversation.agent_id)
        return None, SimpleNamespace(content="unknown")

    monkeypatch.setattr(agent_runtime.AgentRuntime, "respond", respond)
    with SessionLocal() as db:
        specialist = Agent(name="库存核验")
        db.add(specialist)
        db.flush()
        result = asyncio.run(
            run_subagent(
                db,
                arguments={
                    "agent_id": agent["id"],
                    "task": "库存核验",
                    "candidate_agent_ids": [specialist.id],
                    "max_expert_runs": 2,
                },
                parent_run_id="parent",
            )
        )
        assert calls == [specialist.id, agent["id"]]
        assert result["routing"] == {"automatic": True, "switched": True}
        assert result["metrics"]["expert_runs"] == 2


def test_no_auto_redispatch_after_tool_attempt(agent, monkeypatch):
    async def respond(self, db, conversation, message, *, parent_run_id):
        db.add(ToolInvocation(run_id=run_id_var.get(), tool_name="send", status="failed"))
        db.flush()
        return None, SimpleNamespace(content="unknown")

    monkeypatch.setattr(agent_runtime.AgentRuntime, "respond", respond)
    with SessionLocal() as db:
        specialist = Agent(name="库存核验")
        db.add(specialist)
        db.flush()
        result = asyncio.run(
            run_subagent(
                db,
                arguments={"agent_id": agent["id"], "task": "库存核验", "candidate_agent_ids": [specialist.id]},
                parent_run_id="parent",
            )
        )
        assert not result["retry_run_id"]
        assert not result["routing"]["switched"]
        assert result["quality"]["needs_review"]


def test_worker_claim_restores_goal_before_next_turn(client, conversation, monkeypatch):
    run_id, checkpoint, iteration = capture_timeout_checkpoint(client, conversation, monkeypatch)
    boundary = task_recovery._goal_boundary(
        {"goal_plan": {"stages": [{"status": "passed"}, {"status": "repair"}], "repair_rounds": 2}}
    )
    checkpoint[0][task_recovery.MARK]["goal_boundary"] = boundary
    restore_running(run_id, checkpoint, iteration)
    monkeypatch.setattr(task_recovery, "dead_worker", lambda host, pid: True)
    restored = []

    async def resume(self):
        restored.append(self._ctx.data["goal_plan"])

    monkeypatch.setattr(HarnessRun, "run", resume)
    with SessionLocal() as db:
        asyncio.run(task_recovery.recover(db, db.get(Run, run_id)))
    assert restored[0]["repair_rounds"] == 2
    assert restored[0]["stages"] == boundary["plan"]["stages"]

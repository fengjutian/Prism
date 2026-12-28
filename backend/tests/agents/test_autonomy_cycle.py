import asyncio
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock, MagicMock, Mock

import pytest

from app.core.errors import AppError
from app.services.agents.collaboration import subagents
from app.services.agents.delivery import task_review
from app.services.agents.delivery.stage_acceptance import decide
from app.services.agents.planning.continuation import cover_outputs
from app.services.agents.recovery.unattended import _claim_attempt


def test_missed_outputs_get_dependent_stage():
    criteria = [str(i) for i in range(18)]
    stages = cover_outputs([], ["报告.csv", "a.json", "a.json"], criteria)
    assert stages[-1]["depends_on"] == ["s1", "s2"]
    assert stages[-1]["criteria"] == ["报告.csv exists", "a.json exists"]
    assert sum(len(s["criteria"]) for s in stages) == 20
    verdict = decide(
        {"verdict": "pass", "covered": [1]},
        criteria=["报告.csv exists"],
        evidence={"file_paths": {"id": "其他.csv"}, "verified_files": ["id"]},
    )
    assert verdict["verdict"] == "repair"


def test_review_budget_preflight_blocks_entire_batch(monkeypatch):
    run = AsyncMock()
    monkeypatch.setattr(subagents, "run_subagent", run)
    tasks = [
        {"agent_id": "a", "task": "one"},
        {"agent_id": "b", "task": "two", "reviewer_agent_id": "c", "max_expert_runs": 1},
    ]
    with pytest.raises(AppError):
        asyncio.run(subagents.run_subagent_batch(Mock(), arguments={"tasks": tasks}, parent_run_id="p"))
    run.assert_not_awaited()


def test_contradictions_and_correlated_recovery():
    events = []
    ctx = Obj(data={"validation_passed": True, "profile": {"intent": "code"}}, turn=1)
    recorder = Obj(event=lambda name, **fields: events.append((name, fields)))

    def report(name, args, result):
        task_review.observe(
            ctx, Obj(name=name, arguments=args), Obj(status="succeeded", result=result, error_code=None), recorder
        )

    report("shell.exec", {"command": "pytest"}, {"ok": True, "exit_code": 0, "returncode": 1})
    assert not ctx.data.get("validation_passed")
    assert ctx.data["replan"] == "shell.exec"
    report("other", {}, {"ok": True})
    assert not any(n == "task.recovery_lesson" for n, _ in events)
    report("workspace.run_script", {"script": "test"}, {"exit_code": 0})
    lessons = [payload for name, payload in events if name == "task.recovery_lesson"]
    assert lessons == [{"intent": "code", "failed_tool": "shell.exec", "recovered_with": "workspace.run_script"}]
    db = Mock()
    db.execute.return_value.all.return_value = [("succeeded", lessons[0])]
    history = task_review.experience(
        db, Obj(id="r", agent_id="a", key_id="k"), "code", ["shell.exec", "workspace.run_script"]
    )
    assert history["alternatives"] == [["shell.exec", "workspace.run_script"]]


def test_unattended_retry_budget_is_revision_scoped():
    attempts = {}
    key = ("tenant", "run")
    assert _claim_attempt(attempts, key, "one", 0)
    assert not _claim_attempt(attempts, key, "one", 29)
    assert _claim_attempt(attempts, key, "one", 30)
    assert _claim_attempt(attempts, key, "one", 90)
    assert not _claim_attempt(attempts, key, "one", 999)
    assert _claim_attempt(attempts, key, "two", 999)


def test_workspace_only_shares_direct_dependencies(monkeypatch):
    received = {}

    async def run(db, *, arguments, parent_run_id):
        received[arguments["task"]] = arguments.get("_dependency_results")
        return {
            "answer": "ok",
            "quality": {"accepted": True},
            "verified_outputs": [{"artifact_id": arguments["task"]}],
        }

    monkeypatch.setattr(subagents, "run_subagent", run)
    monkeypatch.setattr(subagents, "SessionLocal", MagicMock())
    db = Mock()
    db.get.return_value = None
    tasks = [{"agent_id": "a", "task": n, "max_expert_runs": 1} for n in ["a", "b", "c"]]
    tasks[2]["depends_on"] = [0]
    asyncio.run(subagents.run_subagent_batch(db, arguments={"tasks": tasks}, parent_run_id="p"))
    assert received["b"] is None
    assert received["c"][0]["verified_outputs"] == [{"artifact_id": "a"}]

import asyncio
import hashlib
import json
from types import SimpleNamespace

import pytest

from app.core.errors import AppError
from app.core.request_context import run_id_var
from app.db.session import SessionLocal
from app.models.entities import Agent, Run, RunCost, ToolArtifact
from app.services.agents.collaboration.expert_intelligence import recommend
from app.services.agents.collaboration.subagent_quality import assess_subagent_delivery
from app.services.agents.collaboration.subagents import _aggregate_batch_results, _tree_usage, run_subagent
from app.services.agents.delivery import task_review
from app.services.agents.delivery.stage_acceptance import collect_evidence, decide
from app.services.agents.runtime import agent_runtime


def test_delivery_requires_matching_evidence_and_real_file():
    criterion = {"criterion": "unrelated", "passed": True, "evidence": []}
    result = {"summary": "done", "status": "completed", "artifacts": ["a.csv"], "criteria": [criterion]}

    def assess():
        return assess_subagent_delivery(
            result, require_criteria=True, expected_criteria=["inventory"], verified_artifacts={"a.csv"}
        )

    assert not assess()["accepted"]
    criterion["evidence"] = ["#42"]
    assert not assess()["accepted"]
    criterion["criterion"] = "inventory"
    assert assess()["accepted"]
    assert not assess_subagent_delivery(result, require_criteria=True)["accepted"]


def test_stage_requires_file_and_test_receipt():
    ctx = SimpleNamespace(
        data={"verified_files": {"a": "missing", "b": "verified"}, "artifact_paths": {"a": "a.csv", "b": "b.csv"}}
    )

    def check(text):
        return decide(
            {"verdict": "pass", "covered": [1]}, criteria=[text], evidence=collect_evidence(ctx, stage={})
        )["verdict"]

    assert check("a.csv exists") == "repair"
    assert check("b.csv exists") == "pass"
    assert check("测试通过") == "repair"
    ctx.data["delivery"] = {"receipts": {"tests": {"passed": True}}}
    assert check("测试通过") == "repair"
    ctx.data["delivery"]["receipts"]["tests"]["call_id"] = "test-1"
    assert check("测试通过") == "pass"


def test_auto_aggregation_rejects_tie_and_failed_quality():
    def vote(i, value, accepted):
        return {"status": "succeeded", "index": i, "result": {"quality": {"accepted": accepted}, "answer": value}}

    rows = [vote(0, "A", False)]
    assert _aggregate_batch_results(rows, "review")["answer"] is None
    rows.extend([vote(1, "A", True), vote(2, "B", True)])
    assert _aggregate_batch_results(rows, "consensus")["status"] == "no_consensus"
    rows.append(vote(3, "B", True))
    assert _aggregate_batch_results(rows, "consensus")["answer"] == "B"


def test_tree_counts_each_attempt_once(agent):
    with SessionLocal() as db:
        for key, parent in [
            ("first", None),
            ("retry", None),
            ("review", None),
            ("nested", "first"),
            ("other", None),
        ]:
            db.add(Run(id=key, parent_run_id=parent, prompt_tokens=2, completion_tokens=3))
            db.add(RunCost(run_id=key, total_cost_micros=4))
        db.flush()
        seen = set()
        assert _tree_usage(db, {"first", "retry", "review"}, seen) == (20, 16)
        assert _tree_usage(db, {"nested", "review"}, seen) == (0, 0)


def test_cold_expert_and_review_budget(agent):
    with SessionLocal() as db:
        child = Agent(name="数据专家", skill_names=["库存分析"])
        db.add_all([child, Agent(source="eval", name="eval:库存分析")])
        db.flush()
        assert recommend(db, task="核验库存")[0].agent_id == child.id
        with pytest.raises(AppError, match="独立审查"):
            asyncio.run(
                run_subagent(
                    db,
                    arguments={
                        "task": "核验库存",
                        "agent_id": child.id,
                        "reviewer_agent_id": agent["id"],
                        "max_expert_runs": 1,
                    },
                    parent_run_id="parent",
                )
            )


@pytest.mark.parametrize("case", ["valid", "other_run", "tampered"])
def test_child_artifact_integrity(agent, tmp_path, monkeypatch, case):
    path = tmp_path / "inventory.csv"
    path.write_bytes(b"9" if case == "tampered" else b"7")
    monkeypatch.setattr(task_review, "stored_path", lambda item: path)

    async def respond(self, db, conversation, message, *, parent_run_id):
        db.add(
            ToolArtifact(
                invocation_id="inv",
                run_id="other" if case == "other_run" else run_id_var.get(),
                agent_id=conversation.agent_id,
                tool_name="export",
                path=path.name,
                size_bytes=1,
                sha256=hashlib.sha256(b"7").hexdigest(),
            )
        )
        db.flush()
        content = json.dumps(
            {
                "summary": "exported",
                "artifacts": [path.name],
                "criteria": [{"criterion": "csv", "passed": True, "evidence": [path.name]}],
            }
        )

        return None, SimpleNamespace(content=content)

    monkeypatch.setattr(agent_runtime.AgentRuntime, "respond", respond)
    with SessionLocal() as db:
        result = asyncio.run(
            run_subagent(
                db,
                arguments={
                    "task": "export",
                    "acceptance_criteria": ["csv"],
                    "agent_id": agent["id"],
                    "max_expert_runs": 1,
                },
                parent_run_id="parent",
            )
        )
        assert result["quality"]["accepted"] is (case == "valid")

import asyncio
from types import SimpleNamespace

import pytest

from app.core.errors import AppError
from app.db.session import SessionLocal
from app.models.entities import Agent, ExpertPerformanceEvent, Run, RunEvent
from app.services.agents.collaboration import subagents
from app.services.agents.collaboration.batch_plan import BatchShares, dependencies
from app.services.agents.collaboration.expert_intelligence import domain_profiles, recommend
from app.services.agents.delivery.task_review import experience, prioritize_tools
from app.services.agents.runtime.task_assist import compact_history


@pytest.mark.parametrize("edges", [[[0]], [[1], [0]], [[2]], [[True]]])
def test_invalid_dependency(edges):
    with pytest.raises(AppError):
        dependencies([{"depends_on": e} for e in edges])


def test_parallel_dependencies_and_quality(monkeypatch, agent):
    started = set()
    both = asyncio.Event()

    async def run(db, *, arguments, parent_run_id):
        name = arguments["task"]
        started.add(name)
        if name in ("a", "b"):
            if started == {"a", "b"}:
                both.set()
            await asyncio.wait_for(both.wait(), 2)
        if name == "c":
            assert arguments["_dependency_results"] == [{"index": 1, "answer": "a"}]
        return {"answer": name, "quality": {"accepted": name != "b"}}

    monkeypatch.setattr(subagents, "run_subagent", run)
    tasks = [
        {"agent_id": agent["id"], "task": name, "depends_on": edges, "max_expert_runs": 1}
        for name, edges in [("c", [1]), ("a", []), ("b", []), ("d", [2])]
    ]
    with SessionLocal() as db:
        batch = asyncio.run(
            subagents.run_subagent_batch(
                db,
                arguments={"tasks": tasks, "max_concurrency": 2, "dynamic_budget": True, "token_budget": 400},
                parent_run_id="batch",
            )
        )
    assert batch["succeeded"] == 3
    assert started == {"a", "b", "c"}
    assert batch["results"][3]["error_code"] == "dependency_failed"
    assert batch["results"][0]["allocated_budget"]["token_budget"] > 100


def test_reserve_release_and_caps():
    tasks = [{"budget_weight": 3}, {"token_budget": 60}]
    shares = BatchShares(
        tasks, {"dynamic_budget": True, "token_budget": 200, "cost_budget_micros": 80}, {"token_budget": 100}
    )
    assert shares.reserve(0, tasks[0]) == {"token_budget": 75, "cost_budget_micros": 60}
    shares.settle(
        0, SimpleNamespace(consumed_tokens=20, held_tokens=5, consumed_cost_micros=15, held_cost_micros=5)
    )
    assert shares.reserve(1, tasks[1]) == {"token_budget": 60, "cost_budget_micros": 60}


def test_compression_preserves_evidence_and_recent_turns():
    user = {"role": "user", "content": "user"}
    answer = {
        "role": "assistant",
        "content": "x" * 700 + " decision: keep " + "x" * 400 + " artifact: report.csv " + "x" * 500,
    }
    messages = [dict(user), answer, dict(user), dict(user), answer, dict(user)]
    result, saved = compact_history(messages)
    assert saved > 0 and "report.csv" in result[1]["content"] and "decision: keep" in result[1]["content"]
    assert result[1]["role"] == "assistant" and result[-3:] == messages[-3:]


def test_scoped_learning_and_order(agent):
    with SessionLocal() as db:
        for index, key, private, name in [
            (1, "k", False, "good"),
            (2, "other", False, "foreign"),
            (3, "k", True, "private"),
        ]:
            run_id = f"prior{index}"
            db.add(
                Run(
                    id=run_id,
                    key_id=key,
                    agent_id=agent["id"],
                    status="succeeded",
                    chat_controls={"temporary": private},
                )
            )
            db.add(
                RunEvent(
                    run_id=run_id, seq=1, type="task.strategy", payload={"intent": "code", "successful": [name]}
                )
            )
        db.flush()
        names = ["foreign", "private", "good"]
        current = Run(id="current", agent_id=agent["id"], key_id="k")
        history = experience(db, current, "code", names)
        assert history["preferred"] == ["good"]
        tools = [{"function": {"name": n}} for n in names]
        assert prioritize_tools(tools, {"tool_history": history})[0] == tools[2]
        assert prioritize_tools(tools, {"tool_history": history, "strategy": {"good": False}})[-1] == tools[2]
        current.chat_controls = {"excluded": True}
        assert not experience(db, current, "code", names)


def test_domain_changes_routing(agent):
    with SessionLocal() as db:
        pair = [Agent(name="A"), Agent(name="B")]
        db.add_all(pair)
        db.flush()
        for i, a in enumerate(pair):
            for domain in ("code", "research"):
                run_id = f"{domain}{i}"
                db.add(
                    ExpertPerformanceEvent(agent_id=a.id, run_id=run_id, accepted=(domain == "code") == bool(i))
                )
                db.add(RunEvent(run_id=run_id, seq=1, type="task.intent", payload={"intent": domain}))
        db.flush()
        pool = {a.id for a in pair}
        assert domain_profiles(db)[pair[1].id]["code"]["accepted"] == 1
        assert recommend(db, task="代码", candidates=pool)[0].agent_id == pair[1].id
        assert recommend(db, task="调研", candidates=pool)[0].agent_id == pair[0].id


def test_keep_separated_constraints_in_older_user_turn():
    constraints = ["必须使用原表", "禁止覆盖原件", "不要联网", "验收全部条目"]
    content = ("x" * 300).join(["", *constraints, ""])
    messages = [{"role": "user", "content": content}] + [{"role": "user", "content": "next"} for _ in range(3)]
    compact, saved = compact_history(messages)
    assert saved > 0
    assert all(text in compact[0]["content"] for text in constraints)

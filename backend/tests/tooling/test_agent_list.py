"""`agent_list`：派活前先看见有哪些 Agent。

重点：只暴露派活需要的最小字段（不泄露提示词/密钥），并且标出「自己」。
"""

from __future__ import annotations

from app.db.session import SessionLocal
from app.services.tooling.builtin.agents import (
    AGENT_LIST_TOOL,
    ensure_agent_list_tool,
    run_agent_list,
)
from app.services.tooling.core.offload import DEFAULT_ALLOWED_TOOLS


def test_timeline_and_comparison(client, agent):
    from datetime import datetime, timedelta

    from app.models.entities import Run, ToolInvocation
    from app.services.execution.run_analysis import analyze

    start = datetime(2025, 1, 1)

    def at(seconds):
        return start + timedelta(seconds=seconds)

    with SessionLocal() as db:
        owner = agent["id"]
        for key, conversation in [("first", "here"), ("retry", "here"), ("other", "outside")]:
            db.add(Run(id=key, conversation_id=conversation, agent_id=owner, started_at=start, finished_at=at(10)))
        for run_id, left, right in [("first", 1, 6), ("first", 4, 8), ("retry", 1, 3)]:
            db.add(
                ToolInvocation(
                    run_id=run_id,
                    tool_name="local_directory.read",
                    status="succeeded",
                    started_at=at(left),
                    finished_at=at(right),
                    arguments={"path": "home.css"},
                )
            )
        db.flush()
        report = analyze(db, "run.timeline", {"run_id": "first"}, "now", owner, "here")
        assert report["unattributed_ms"] == 3000
        assert report["repeated_reads"] == 1 and report["slowest_call"]["duration_ms"] == 5000
        diff = analyze(db, "run.compare", {"before": "first", "after": "retry"}, "now", owner, "here")
        assert diff["first_different_call"]["step"] == 2
        assert not analyze(db, "run.timeline", {"run_id": "other"}, "now", owner, "here")["found"]
        from app.models.entities import RunEvent

        pair = {"before": "first", "after": "retry"}
        assert analyze(db, "run.compare_tools", pair, "now", owner, "here")["changes"] is None
        for key, deferred in [("first", ["shell.exec"]), ("retry", [])]:
            db.add(
                RunEvent(
                    run_id=key,
                    seq=1,
                    type="model.request",
                    payload={"tools": ["shell.exec"], "deferred_tools": deferred},
                )
            )
        db.flush()
        assert analyze(db, "run.compare_tools", pair, "now", owner, "here")["changes"] == [
            {"tool": "shell.exec", "before": "deferred", "after": "direct"}
        ]


def test_stop_report_is_scoped_to_conversation(client, agent):
    from app.models.entities import Run, RunEvent, ToolInvocation
    from app.services.execution.runs import explain_stop

    with SessionLocal() as db:
        owner = agent["id"]
        for key, conversation in [("old", "here"), ("current", "here"), ("foreign", "elsewhere")]:
            db.add(Run(id=key, agent_id=owner, conversation_id=conversation, status="failed"))
        db.add(RunEvent(run_id="old", seq=3, type="run.failed"))
        db.add(ToolInvocation(run_id="old", tool_name="echo", status="succeeded"))
        db.flush()
        report = explain_stop(db, None, "current", owner, "here")
        assert report["run_id"] == "old" and report["reason"] == "停止原因未知"
        assert report["last_successful_tool"]["tool"] == "echo" and report["last_event"]["seq"] == 3
        assert not explain_stop(db, "foreign", "current", owner, "here")["found"]


def test_access_diagnostic_distinguishes_registration_policy_and_turn(client, agent):
    from app.models.entities import Agent
    from app.services.tooling.builtin.agents import ACCESS_TOOL, ensure_access_tool, explain_access

    with SessionLocal() as db:
        ensure_access_tool(db)
        ensure_access_tool(db)
        current = db.get(Agent, agent["id"])
        current.tool_names = ["echo"]
        current.directory_guard_enabled = True
        result = explain_access(db, ACCESS_TOOL, current.id, ["echo"])
        assert result["enabled"] and result["policy_allowed"] and result["directory_guard_enabled"]
        assert result["binding_allows"] is False and result["offered_this_turn"] is False
        assert explain_access(db, ACCESS_TOOL, current.id, [ACCESS_TOOL])["offered_this_turn"] is True
        missing = explain_access(db, "nonexistent", current.id, None)
        assert missing["registered"] is False and missing["offered_this_turn"] is None


def test_agent_list_marks_self_and_others(client, agent):
    other = client.post(
        "/api/v1/agents",
        json={"name": "前端 Agent", "description": "负责页面还原"},
    ).json()

    with SessionLocal() as db:
        result = run_agent_list(db, {}, current_agent_id=agent["id"])

    by_name = {item["name"]: item for item in result["agents"]}
    assert by_name[agent["name"]]["is_self"] is True
    assert by_name[other["name"]]["is_self"] is False
    assert by_name[other["name"]]["description"] == "负责页面还原"
    assert result["count"] == len(result["agents"])


def test_agent_list_exposes_only_whitelisted_fields(client, agent):
    with SessionLocal() as db:
        result = run_agent_list(db, {}, current_agent_id=agent["id"])

    assert set(result["agents"][0]) == {"id", "name", "description", "model", "is_self"}


def test_agent_list_filters_by_query(client, agent):
    client.post("/api/v1/agents", json={"name": "后端 Agent", "description": "接口与服务"})

    with SessionLocal() as db:
        result = run_agent_list(db, {"query": "后端"}, current_agent_id=agent["id"])

    assert [item["name"] for item in result["agents"]] == ["后端 Agent"]


def test_agent_list_respects_limit(client, agent):
    for index in range(3):
        client.post("/api/v1/agents", json={"name": f"Agent {index}"})

    with SessionLocal() as db:
        result = run_agent_list(db, {"limit": 2}, current_agent_id=agent["id"])

    assert result["count"] == 2
    assert result["truncated"] is True


def test_agent_list_registers_once(client):
    with SessionLocal() as db:
        assert ensure_agent_list_tool(db) == [AGENT_LIST_TOOL]
        db.commit()
    with SessionLocal() as db:
        assert ensure_agent_list_tool(db) == []


def test_agent_list_is_default_allowed():
    assert AGENT_LIST_TOOL in DEFAULT_ALLOWED_TOOLS

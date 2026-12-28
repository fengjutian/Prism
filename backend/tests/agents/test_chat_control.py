from prism_harness.types import ToolCall, ToolOutcome

from app.services.agents.runtime.chat_control import WorkCheck
from app.services.agents.tools.capability_plan import CapabilityPlan


def test_alternating_failures_are_limited_without_blocking_new_parameters():
    work = WorkCheck()
    first = ToolCall("a", "lookup", {"x": 1, "y": 2})
    other = ToolCall("b", "search", {})
    for _ in range(3):
        assert not work.blocked_reason(first)
        work.record(first, ToolOutcome(status="failed"))
        work.record(other, ToolOutcome(status="error"))
    assert work.blocked_reason(ToolCall("different", "lookup", {"y": 2, "x": 1})) == "repeated_failure"
    assert not work.blocked_reason(ToolCall("new", "lookup", {"x": 2}))
    assert work.blocked_reason(other) == "repeated_failure"


def test_failed_check_cannot_be_cleared_by_unrelated_success():
    work = WorkCheck()
    check = ToolCall("id", "workspace.smoke_test", {"selector": "one"})
    work.record(check, ToolOutcome(status="succeeded", result={"ok": False}))
    work.record(
        ToolCall("id2", "workspace.smoke_test", {"selector": "two"}),
        ToolOutcome(status="succeeded", result={"ok": True}),
    )
    assert work.conflicts("全部通过")
    assert not work.conflicts("尚未全部通过")
    assert not work.conflicts("Not all tests passed")
    work.record(check, ToolOutcome(status="succeeded", result={"ok": True}))
    assert not work.outstanding


def test_workspace_acceptance():
    work = WorkCheck()
    build = ToolCall("a", "workspace.managed_run", {"script": "build", "output": "index.html"})
    deliver = ToolCall("b", "workspace.managed_deliver", {"path": "index.html"})
    run = {"status": "succeeded", "exit_code": 0}
    artifact = {"artifact_id": "id", "download_url": "/api/v1/artifacts/id/download"}
    work.record(build, ToolOutcome("succeeded", run))
    work.record(deliver, ToolOutcome("succeeded", {**artifact, "size": 0}))
    assert len(work.failed_deliveries) == 2
    work.record(build, ToolOutcome("succeeded", {**run, "output": "index.html", "exit_code": 1}))
    assert len(work.failed_deliveries) == 2
    work.record(build, ToolOutcome("succeeded", {**run, "output": "index.html"}))
    work.record(deliver, ToolOutcome("succeeded", {**artifact, "size": 52}))
    assert not work.failed_deliveries and not work.outstanding
    assert list(work.deliveries.values()) == ["id"]


def test_planning_and_question_guidance_tracks_offered_tools():
    plan = CapabilityPlan()
    for names in ([], ["echo"], ["ask_user_question"], ["write_todos", "ask_user_question"]):
        hint = plan.guide([], names)[0]["content"]
        assert ("先调用 ask_user_question" in hint) == ("ask_user_question" in names)
        assert ("先用 write_todos" in hint) == ("write_todos" in names)

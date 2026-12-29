from prism_harness.types import ToolOutcome

from app.services.agents.tools.capability_plan import ACCESS, SEARCH, CapabilityPlan


def test_discovery_limit_is_local_and_preserves_authorized_alternatives():
    tools = [{"function": {"name": name}} for name in (ACCESS, SEARCH, "echo")]
    plan = CapabilityPlan()
    for turn in range(1, 9):
        plan.observe(turn, ACCESS, ToolOutcome("succeeded", {"registered": True}))
    assert plan.snapshot(tools)["reason"] == "probe_limit"
    assert plan.offered(tools) == tools[2:]
    plan.observe(9, "echo", ToolOutcome("succeeded"))
    assert plan.phase == "execute"
    assert plan.offered(tools) == tools[2:]
    assert CapabilityPlan().snapshot(tools)["offered"] == 3


def test_no_alternative_and_denied_tool_lead_to_text_only():
    plan = CapabilityPlan()
    plan.observe(1, "write", ToolOutcome("denied"))
    assert plan.snapshot([{"function": {"name": ACCESS}}])["phase"] == "fallback"
    assert not plan.offered([{"function": {"name": "write"}}])


def test_discovery_misses_survive_intervening_calls_without_mutating_history():
    history = [{"role": "system", "content": "agent"}]
    plan = CapabilityPlan()
    assert SEARCH in plan.guide(history, [SEARCH])[0]["content"]
    assert history[0]["content"] == "agent"
    for turn in range(1, 4):
        plan.observe(turn, SEARCH, ToolOutcome("succeeded", {"matched": 0}))
        plan.observe(turn, "current_time", ToolOutcome("succeeded"))
    assert plan.phase == "replan"
    assert plan.calls == 6


def test_missing_tool_names_are_reported_in_the_user_notice():
    plan = CapabilityPlan()
    for turn, requested in enumerate(("artifact.create", "artifact.write", "knowledge.list"), start=1):
        plan.observe(
            turn,
            ACCESS,
            ToolOutcome("succeeded", {"tool_name": requested, "registered": False}),
        )
    assert plan.reason == "unavailable"
    assert plan.missing_tools == ["artifact.create", "artifact.write", "knowledge.list"]
    notice = plan.user_notice()
    assert "工具权限提示" in notice
    assert "artifact.create" in notice
    assert "artifact.write" in notice


def test_denied_tool_call_names_the_tool_in_the_user_notice():
    plan = CapabilityPlan()
    plan.observe(1, "workspace.managed_write", ToolOutcome("denied"))
    assert plan.reason == "denied"
    assert plan.missing_tools == ["workspace.managed_write"]
    assert "workspace.managed_write" in plan.user_notice()


def test_invalid_calls_are_not_permission_denials():
    plan = CapabilityPlan()
    for code in ("tool_arguments_invalid", "tool_not_found", "tool_execution_failed"):
        plan.observe(1, "ppt.set_notes", ToolOutcome("denied", error_code=code))
    assert not plan.user_notice()
    plan.observe(2, "ppt.set_notes", ToolOutcome("denied", error_code="policy_denied"))
    assert "ppt.set_notes" in plan.user_notice()

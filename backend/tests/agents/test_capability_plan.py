from prism_harness.types import ToolOutcome

from app.services.agents.capability_plan import ACCESS, SEARCH, CapabilityPlan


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

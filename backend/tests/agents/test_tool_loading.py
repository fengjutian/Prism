from types import SimpleNamespace

from app.core.config import settings
from app.services.agents.tools.run_tool_execution import load_deferred
from app.services.agents.tools.run_tools import apply_tool_search
from app.services.agents.tools.tool_loading import CHECKPOINT_TOOLS, checkpoint_tools


def schemas(size):
    return [
        {
            "type": "function",
            "function": {
                "name": f"tool.{i}",
                "description": "read",
                "parameters": {"type": "object", "properties": {"id": {"type": "string"}}},
            },
        }
        for i in range(size)
    ]


def test_bound_tail_can_load_then_resume_only_current_names(monkeypatch):
    monkeypatch.setattr(settings, "tool_search_enabled", True)
    monkeypatch.setattr(settings, "tool_search_min_tools", 1)
    monkeypatch.setattr(settings, "tool_search_top_k", 2)
    specs = schemas(120)
    bound = {s["function"]["name"] for s in specs}

    def window(catalog, previous=None):
        return apply_tool_search(specs=catalog, bound_names=bound, query="请执行tool.119。", restored=previous)

    head, names, tail = window(specs)
    assert names[0] == "tool.119"
    assert len(head) == 4 and len(tail) == 119
    assert "tool.80" not in names
    state = SimpleNamespace(tool_names=names, tool_specs=head, deferred_specs=tail)
    assert load_deferred(state, ["tool.80", "tool.80", "tool.90", "invalid"]) == ["tool.80", "tool.90"]
    assert specs[80] in head and specs[90] in head
    first = {}
    checkpoint_tools(first, state)
    assert first[CHECKPOINT_TOOLS] == ["tool.119", "tool.80", "tool.90"]
    resumed, visible, remaining = window(specs[:90], first[CHECKPOINT_TOOLS])
    assert "tool.119" not in visible and "tool.90" not in visible
    assert specs[80] in resumed and specs[80] not in remaining
    assert len(visible) == len(set(visible))


def test_char_budget_and_legacy_checkpoint(monkeypatch):
    monkeypatch.setattr(settings, "tool_search_enabled", True)
    monkeypatch.setattr(settings, "tool_search_min_tools", 24)
    monkeypatch.setattr(settings, "tool_search_min_chars", 400)
    specs = schemas(2)
    specs[0]["function"]["description"] = "x" * 1000
    head, names, tail = apply_tool_search(specs=specs, bound_names={"tool.0"}, query="", restored=None)
    assert names == ["tool.1", "tool_search"]
    assert tail == specs[:1] and head[0] == specs[1]
    monkeypatch.setattr(settings, "tool_search_enabled", False)
    assert apply_tool_search(specs=specs, bound_names=set(), query="")[0] == specs

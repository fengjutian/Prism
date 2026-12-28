"""渐进式工具加载（docs/features/tools/progressive-tool-loading.md）。"""

from __future__ import annotations

from types import SimpleNamespace

from app.core.config import settings
from app.services.agents.runtime import agent_runtime as agent_runtime_module
from app.services.model_providers.model_gateway import ModelProvider, ModelReply, StreamDone
from app.services.tooling.core.search import (
    DEFERRED_SUFFIX,
    TOOL_SEARCH_NAME,
    deferred_reference,
    hybrid_search,
    score,
    search,
    semantic_search,
    split_specs,
    tool_search_spec,
)

SCHEMA = {"type": "object", "properties": {}, "additionalProperties": False}


def _spec(name: str, description: str = "") -> dict:
    return {
        "type": "function",
        "function": {"name": name, "description": description or name, "parameters": SCHEMA},
    }


# ---------------------------------------------------------------------------
# 纯函数
# ---------------------------------------------------------------------------


def test_split_keeps_everything_when_below_threshold():
    specs = [_spec(f"t{i}") for i in range(3)]
    core, deferred = split_specs(specs, bound_names=set(), min_tools=24, min_chars=24000)
    assert core == specs
    assert deferred == []


def test_split_defers_the_long_tail():
    specs = [_spec(f"t{i}", "x" * 100) for i in range(10)]
    core, deferred = split_specs(specs, bound_names=set(), min_tools=3, min_chars=0)
    assert len(core) == 3
    assert [spec["function"]["name"] for spec in deferred] == [f"t{i}" for i in range(3, 10)]


def test_bound_tools_stay_in_core():
    specs = [_spec(f"t{i}") for i in range(10)]
    core, deferred = split_specs(specs, bound_names={"t9"}, min_tools=2, min_chars=0)
    assert "t9" in [spec["function"]["name"] for spec in core]
    assert "t9" not in [spec["function"]["name"] for spec in deferred]


def test_deferred_reference_hides_the_schema():
    reference = deferred_reference(_spec("conn-github.create_issue", "创建 issue"))
    function = reference["function"]
    assert function["name"] == "conn-github.create_issue"
    assert function["description"].endswith(DEFERRED_SUFFIX.strip())
    # 参数被清空：模型看到「存在」，但拿不到参数表
    assert function["parameters"]["properties"] == {}


def test_tool_search_spec_is_stable():
    spec = tool_search_spec(5)
    assert spec["function"]["name"] == TOOL_SEARCH_NAME
    assert spec["function"]["parameters"]["required"] == ["query"]
    assert tool_search_spec(5) == spec


def test_score_prefers_name_matches():
    by_name = _spec("create_issue", "issue helper")
    by_description = _spec("tool_x", "create issue here")
    assert score("create issue", by_name) > score("create issue", by_description)


def test_project_intents_rank_only_existing_candidates():
    catalog = [_spec("generic", "运行测试类型检查"), _spec("shell.test"), _spec("shell.typecheck")]
    assert search(catalog, "请运行测试", limit=1) == ([catalog[1]], True)
    assert search(catalog, "type check", limit=1) == ([catalog[2]], True)
    assert search(catalog, "SHELL.TEST", limit=1) == ([catalog[1]], True)
    assert search(catalog[:1], "npm run dev", limit=1) == (catalog[:1], False)


def test_search_falls_back_to_the_head_of_the_catalog():
    catalog = [_spec("a", "alpha"), _spec("b", "beta")]
    matches, matched = search(catalog, "完全无关的词", limit=1)
    assert matched is False
    assert [spec["function"]["name"] for spec in matches] == ["a"]


def test_semantic_search_uses_embedding_similarity():
    class Provider:
        def embed(self, texts):
            assert len(texts) == 3
            return [[1.0, 0.0], [0.0, 1.0], [1.0, 0.0]]

    catalog = [_spec("calendar", "list events"), _spec("mail", "send a message")]
    matches, matched = semantic_search(catalog, "contact someone", provider=Provider(), limit=1)

    assert matched is True
    assert [spec["function"]["name"] for spec in matches] == ["mail"]


def test_hybrid_search_returns_safe_explanations():
    class Provider:
        def embed(self, texts):
            return [[1.0, 0.0], [0.0, 1.0], [1.0, 0.0]]

    catalog = [_spec("calendar", "list events"), _spec("mail", "send a message")]
    matches, matched, reasons = hybrid_search(
        catalog, "send message", provider=Provider(), lexical_weight=0.5, limit=1
    )

    assert matched is True
    assert matches[0]["function"]["name"] == "mail"
    assert reasons[0]["name"] == "mail"
    assert "parameters" not in reasons[0]


# ---------------------------------------------------------------------------
# 运行时的准备与加载
# ---------------------------------------------------------------------------


def test_apply_tool_search_is_a_noop_when_disabled(monkeypatch):
    monkeypatch.setattr(settings, "tool_search_enabled", False)
    specs = [_spec(f"t{i}") for i in range(50)]
    applied, names, deferred = agent_runtime_module.AgentRuntime._apply_tool_search(specs=specs, bound_names=set())
    assert applied == specs
    assert deferred == []
    assert names == [f"t{i}" for i in range(50)]


def test_apply_tool_search_defers_when_enabled(monkeypatch):
    monkeypatch.setattr(settings, "tool_search_enabled", True)
    monkeypatch.setattr(settings, "tool_search_min_tools", 2)
    monkeypatch.setattr(settings, "tool_search_min_chars", 100000)
    specs = [_spec(f"t{i}") for i in range(5)]

    applied, names, deferred = agent_runtime_module.AgentRuntime._apply_tool_search(specs=specs, bound_names=set())

    assert len(deferred) == 3
    assert TOOL_SEARCH_NAME in names
    assert names[0] == "t0"
    deferred_refs = [spec for spec in applied if DEFERRED_SUFFIX.strip() in spec["function"]["description"]]
    assert len(deferred_refs) == 3


def test_discovery_helpers_stay_in_core_without_injecting_missing_tools(monkeypatch):
    monkeypatch.setattr(settings, "tool_search_enabled", True)
    monkeypatch.setattr(settings, "tool_search_min_tools", 1)
    specs = [_spec("other"), _spec("shell.capabilities"), _spec("agent.explain_tool_access")]
    _, names, deferred = agent_runtime_module.AgentRuntime._apply_tool_search(specs=specs, bound_names=set())
    assert deferred == specs[:1]
    assert set(names) == {"other", "shell.capabilities", "agent.explain_tool_access", TOOL_SEARCH_NAME}
    _, names, _ = agent_runtime_module.AgentRuntime._apply_tool_search(specs=specs[:2], bound_names=set())
    assert "agent.explain_tool_access" not in names


def test_load_deferred_replaces_the_reference_with_the_full_spec():
    state = SimpleNamespace(
        tool_specs=[_spec("core"), tool_search_spec(), deferred_reference(_spec("t1", "需要加载"))],
        tool_names=["core", TOOL_SEARCH_NAME, "t1"],
        deferred_specs=[_spec("t1", "需要加载")],
    )

    loaded = agent_runtime_module.AgentRuntime._load_deferred(state, ["t1"])

    assert loaded == ["t1"]
    assert state.deferred_specs == []
    assert state.tool_specs[-1]["function"]["parameters"] == SCHEMA
    assert state.tool_names == ["core", TOOL_SEARCH_NAME, "t1"]


# ---------------------------------------------------------------------------
# 端到端：请求里长什么样
# ---------------------------------------------------------------------------


class RecordingProvider(ModelProvider):
    def __init__(self) -> None:
        self.tools: list[dict] = []

    async def generate(self, *, model, messages, tools=None):
        self.tools = list(tools or [])
        return ModelReply(text="好的")

    async def stream(self, *, model, messages, tools=None):
        yield StreamDone(reply=await self.generate(model=model, messages=messages, tools=tools))


def _register_tools(client, agent_id: str, count: int) -> None:
    """注册并**显式放行**：工具默认 deny-by-default，不放行就根本不会进请求。"""
    for index in range(count):
        name = f"demo_{index}"
        response = client.post(
            "/api/v1/tools",
            json={
                "name": name,
                "description": f"演示工具 {index}",
                "input_schema": SCHEMA,
                "execution_type": "builtin",
            },
        )
        assert response.status_code in (200, 201), response.text
        allowed = client.post(
            "/api/v1/policy-rules",
            json={"agent_id": agent_id, "tool_name": name, "effect": "allow", "priority": 100},
        )
        assert allowed.status_code in (200, 201), allowed.text


def _send(client, agent, text="你好"):
    conversation = client.post(f"/api/v1/agents/{agent['id']}/conversations", json={"title": "t"}).json()
    response = client.post(f"/api/v1/conversations/{conversation['id']}/messages", json={"content": text})
    assert response.status_code == 200, response.text


def test_request_carries_deferred_refs_when_enabled(client, monkeypatch):
    agent = client.post("/api/v1/agents", json={"name": "工具很多"}).json()
    _register_tools(client, agent["id"], 4)
    provider = RecordingProvider()
    monkeypatch.setattr(agent_runtime_module, "get_model_provider", lambda: provider)
    monkeypatch.setattr(settings, "tool_search_enabled", True)
    monkeypatch.setattr(settings, "tool_search_min_tools", 2)
    monkeypatch.setattr(settings, "tool_search_min_chars", 10_000_000)

    _send(client, agent)

    names = [tool["function"]["name"] for tool in provider.tools]
    assert TOOL_SEARCH_NAME in names
    assert sum(1 for tool in provider.tools if DEFERRED_SUFFIX.strip() in tool["function"]["description"]) > 0


def test_request_is_unchanged_when_disabled(client, monkeypatch):
    agent = client.post("/api/v1/agents", json={"name": "工具很多"}).json()
    _register_tools(client, agent["id"], 4)
    provider = RecordingProvider()
    monkeypatch.setattr(agent_runtime_module, "get_model_provider", lambda: provider)
    monkeypatch.setattr(settings, "tool_search_enabled", False)

    _send(client, agent)

    names = [tool["function"]["name"] for tool in provider.tools]
    assert TOOL_SEARCH_NAME not in names
    assert all(DEFERRED_SUFFIX.strip() not in tool["function"]["description"] for tool in provider.tools)

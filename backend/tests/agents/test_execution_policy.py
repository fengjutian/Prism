from types import SimpleNamespace as Obj
from unittest.mock import Mock

import pytest

from app.core.config import settings
from app.core.tenancy import DEFAULT_TENANT
from app.services.agents.models import execution_policy as policy
from app.services.agents.runtime import agent_runtime
from app.services.model_providers.model_gateway import ModelReply
from tests.knowledge.test_memory import CapturingProvider


@pytest.fixture
def routing(monkeypatch):
    state = Obj(agent=Obj(model="base"), recorder=Mock(), has_images=False)
    models = {"planning": "planner", "review": "reviewer", "execution": "strong", "vision": "vision"}
    monkeypatch.setattr(settings, "execution_model_routes", {DEFAULT_TENANT: {"base": models}})
    registry = Mock()
    registry.route_for.side_effect = lambda name: Obj(match=name)
    monkeypatch.setattr(policy, "get_registry", lambda: registry)
    return state, registry


def test_escalation_is_sticky_but_respects_limits_and_manual_changes(routing):
    state, _ = routing
    d = {"failure_streak": 1}
    assert policy.select_model(state, d, "execution") == "base"
    d["failure_streak"] = 2
    assert policy.select_model(state, d, "execution") == "strong"
    d["failure_streak"] = 0
    assert policy.select_model(state, d, "execution") == "strong"
    assert state.recorder.event.call_count == 1
    d["failures"] = {"op": "budget"}
    assert policy.select_model(state, d, "execution") == "base"
    d["failures"].clear()
    state.agent.model = "manual"
    assert policy.select_model(state, d, "execution") == "manual"


@pytest.mark.parametrize("trigger", [{"review_retry": True}, {"supplemented": {"attempt": 2}}])
def test_review_and_repeated_supplements_route_once(routing, trigger):
    state, _ = routing
    assert policy.select_model(state, trigger, "execution") == "strong"
    assert trigger["escalations"] == 1


def test_vision_and_exact_route_guards(routing):
    state, registry = routing
    state.has_images = True
    registry.supports_vision.return_value = False
    assert policy.select_model(state, {}, "execution") == "base"
    registry.supports_vision.return_value = True
    assert policy.select_model(state, {}, "execution") == "vision"
    registry.route_for.side_effect = lambda name: Obj(match="*")
    assert policy.select_model(state, {}, "review") == "base"


def test_complex_auto_review_requires_full_coverage(client, conversation, monkeypatch):
    provider = CapturingProvider(
        [
            ModelReply(text=text)
            for text in [
                '{"criteria":["标题","正文","正文","摘要"],"question":""}',
                "标题和正文",
                '{"verdict":"pass","covered":[1,2],"missing":[]}',
                "标题、正文、摘要",
                '{"verdict":"pass","covered":[1,2,3],"missing":[]}',
            ]
        ]
    )
    monkeypatch.setattr(agent_runtime, "get_model_provider", lambda: provider)
    response = client.post(
        "/api/v1/conversations/" + conversation["id"] + "/messages",
        json={"content": "生成一份文档，编写标题、正文，最后加上摘要"},
    )
    assert response.is_success
    assert response.json()["assistant_message"]["content"] == "标题、正文、摘要"
    assert len(provider.calls) == 5
    assert "摘要" in str(provider.calls[3])


@pytest.mark.parametrize("prompt", ["只读分析开发需求，列出风险、约束", "如何实现登录、注册、退出？", "生成标题"])
def test_skip_simple_and_analysis(prompt):
    assert not policy.complex_request(prompt)

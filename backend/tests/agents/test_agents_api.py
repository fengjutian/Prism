"""Agent CRUD、校验与分页。"""

import pytest

from app.core.config import settings
from app.core.model_capabilities import ModelCapabilities
from app.core.prompt_defaults import DEFAULT_SYSTEM_PROMPT
from app.db.session import SessionLocal
from app.models.entities import Agent


def test_create_agent_fills_default_model_and_prompt(client):
    response = client.post("/api/v1/agents", json={"name": "a"})
    assert response.status_code == 201

    body = response.json()
    assert body["model"] == settings.model_name
    assert body["system_prompt"] == DEFAULT_SYSTEM_PROMPT
    assert body["description"] is None
    assert body["id"]


def test_create_agent_honours_explicit_model(client):
    body = client.post("/api/v1/agents", json={"name": "a", "model": "custom-model"}).json()
    assert body["model"] == "custom-model"


@pytest.mark.parametrize("name", ["", "x" * 121])
def test_create_agent_rejects_invalid_name(client, name):
    assert client.post("/api/v1/agents", json={"name": name}).status_code == 422


def test_system_prompt_limit_is_enforced(client, monkeypatch):
    """上限是运行时算出来的（配置 + 上下文预算派生），不是写死的 20000。"""
    monkeypatch.setattr(settings, "agent_system_prompt_max_chars", 1000)
    ok = client.post("/api/v1/agents", json={"name": "a", "system_prompt": "x" * 1000})
    assert ok.status_code == 201, ok.text
    too_long = client.post("/api/v1/agents", json={"name": "a", "system_prompt": "x" * 1001})
    assert too_long.status_code == 422
    assert too_long.json()["error"]["code"] == "validation_error"


def test_system_prompt_limit_never_drops_below_the_floor(monkeypatch):
    """运维把上下文预算调小之后，上限也不掉到 20000 以下。

    否则已经存进去的 prompt 会突然「改不动」（超限的 Agent 连编辑都 422）——
    那是改配置改出来的坏数据。
    """
    monkeypatch.setattr(settings, "context_max_chars", 24000)
    monkeypatch.setattr(settings, "agent_system_prompt_max_chars", 48000)
    assert settings.system_prompt_limit == 20000


def test_me_reports_the_system_prompt_limit(client):
    """前端输入框按这个值设 maxLength，所以它必须跟着配置走。"""
    body = client.get("/api/v1/me").json()
    assert body["system_prompt_max_chars"] == settings.system_prompt_limit


def test_get_agent(client, agent):
    response = client.get(f"/api/v1/agents/{agent['id']}")
    assert response.status_code == 200
    assert response.json()["id"] == agent["id"]


def test_agent_capability_readiness_reports_policy_state(client, agent, echo_tool, allow_echo):
    updated = client.patch(
        f"/api/v1/agents/{agent['id']}",
        json={"tool_names": [echo_tool["name"]]},
    )
    assert updated.status_code == 200, updated.text

    report = client.get(f"/api/v1/agents/{agent['id']}/capability-readiness")
    assert report.status_code == 200, report.text
    assert report.json() == {
        "status": "ready",
        "active_skills": [],
        "missing_skills": [],
        "disabled_skills": [],
        "available_tools": ["echo"],
        "denied_tools": [],
        "unavailable_tools": [],
        "missing_secrets": [],
        "tool_scope": "bound",
    }


def test_agent_capability_readiness_reports_denied_bound_tool(client, agent, echo_tool):
    client.patch(f"/api/v1/agents/{agent['id']}", json={"tool_names": [echo_tool["name"]]})

    report = client.get(f"/api/v1/agents/{agent['id']}/capability-readiness").json()
    assert report["status"] == "degraded"
    assert report["available_tools"] == []
    assert report["denied_tools"] == ["echo"]


def test_agent_capability_readiness_reports_unavailable_bound_tool(client, agent):
    with SessionLocal() as db:
        row = db.get(Agent, agent["id"])
        assert row is not None
        row.tool_names = ["not-installed"]
        db.commit()

    report = client.get(f"/api/v1/agents/{agent['id']}/capability-readiness").json()
    assert report["status"] == "degraded"
    assert report["unavailable_tools"] == ["not-installed"]


def test_agent_reports_current_vision_capability(client, monkeypatch):
    monkeypatch.setattr(settings, "model_provider", "openai_compatible")
    monkeypatch.setattr(
        settings,
        "model_capabilities",
        {
            "vision-model": ModelCapabilities(vision=True),
            "embedding-model": ModelCapabilities(vision=True, embedding=True),
        },
    )
    response = client.post("/api/v1/agents", json={"name": "Vision", "model": "vision-model"})
    assert response.status_code == 201
    assert response.json()["supports_image_input"] is True
    path = f"/api/v1/agents/{response.json()['id']}"
    assert client.get(path).json()["supports_image_input"] is True
    assert client.get("/api/v1/agents").json()["items"][0]["supports_image_input"] is True
    assert client.patch(path, json={"model": "embedding-model"}).json()["supports_image_input"] is False
    monkeypatch.setattr(settings, "model_provider", "ollama")
    assert client.patch(path, json={"model": "vision-model"}).json()["supports_image_input"] is False


def test_get_missing_agent_returns_error_envelope(client):
    response = client.get("/api/v1/agents/does-not-exist")
    assert response.status_code == 404

    error = response.json()["error"]
    assert error["code"] == "not_found"
    assert error["request_id"] == response.headers["X-Request-ID"]


def test_list_agents_is_paginated(client):
    for index in range(3):
        client.post("/api/v1/agents", json={"name": f"agent-{index}"})

    first = client.get("/api/v1/agents", params={"limit": 2}).json()
    assert first["total"] == 3
    assert first["limit"] == 2
    assert first["offset"] == 0
    assert len(first["items"]) == 2

    second = client.get("/api/v1/agents", params={"limit": 2, "offset": 2}).json()
    assert len(second["items"]) == 1
    # 分页边界不能重叠
    assert not {a["id"] for a in first["items"]} & {a["id"] for a in second["items"]}


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 201}, {"offset": -1}])
def test_list_agents_rejects_out_of_range_paging(client, params):
    assert client.get("/api/v1/agents", params=params).status_code == 422


def test_update_agent(client, agent):
    response = client.patch(f"/api/v1/agents/{agent['id']}", json={"name": "renamed"})
    assert response.status_code == 200
    assert response.json()["name"] == "renamed"


def test_update_agent_ignores_unsent_fields(client, agent):
    response = client.patch(f"/api/v1/agents/{agent['id']}", json={})
    assert response.status_code == 200
    assert response.json()["name"] == agent["name"]


def test_update_agent_allows_clearing_description(client, agent):
    response = client.patch(f"/api/v1/agents/{agent['id']}", json={"description": None})
    assert response.status_code == 200
    assert response.json()["description"] is None


@pytest.mark.parametrize("field", ["name", "system_prompt", "model"])
def test_update_agent_rejects_explicit_null(client, agent, field):
    """回归：显式传 null 曾触发 NOT NULL 约束的裸 500。"""
    response = client.patch(f"/api/v1/agents/{agent['id']}", json={field: None})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_delete_agent(client, agent):
    assert client.delete(f"/api/v1/agents/{agent['id']}").status_code == 204
    assert client.get(f"/api/v1/agents/{agent['id']}").status_code == 404


def test_delete_agent_cascades_conversations_and_messages(client, agent, conversation):
    client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "hello"},
    )

    assert client.delete(f"/api/v1/agents/{agent['id']}").status_code == 204
    # 会话与消息应随 Agent 一起消失
    assert client.get(f"/api/v1/conversations/{conversation['id']}/messages").status_code == 404
    assert client.get(f"/api/v1/agents/{agent['id']}/conversations").status_code == 404


def test_delete_missing_agent_returns_404(client):
    assert client.delete("/api/v1/agents/nope").status_code == 404


def test_eval_agents_are_hidden_from_the_list_by_default(client):
    """评测每跑一个用例就建一个 `eval:` 前缀的 Agent，默认不该出现在列表里。"""
    client.post("/api/v1/agents", json={"name": "真实 Agent"})
    client.post("/api/v1/agents", json={"source": "eval", "name": "eval:tools:未授权时工具被拒绝但运行继续"})

    listed = client.get("/api/v1/agents").json()
    assert listed["total"] == 1
    assert [item["name"] for item in listed["items"]] == ["真实 Agent"]
    assert listed["items"][0]["is_eval"] is False

    # 显式要看时（排查评测、清理历史）才带出来。
    with_eval = client.get("/api/v1/agents", params={"include_eval": "true"}).json()
    assert with_eval["total"] == 2
    assert [item["is_eval"] for item in with_eval["items"]].count(True) == 1


def test_ensure_default_ignores_eval_agents(client):
    """只跑过评测的租户仍然算空工作区，按需补一个默认 Agent。"""
    client.post("/api/v1/agents", json={"source": "eval", "name": "eval:baseline:简单问答"})

    listed = client.get("/api/v1/agents", params={"ensure_default": "true"}).json()
    assert listed["total"] == 3
    assert all(item["is_eval"] is False for item in listed["items"])
    assert {item["name"] for item in listed["items"]} == {
        "我的助理",
        "我的助理-需求拆解员",
        "我的助理-风险审查员",
    }


def test_eval_cleanup_checks_persisted_source_and_deletes_conversations(client):
    url = "/api/v1/agents"
    normal = client.post(url, json={"name": "eval:tools:manual"}).json()
    assert normal["source"] == "standard"
    assert client.delete(f"{url}/{normal['id']}?eval_only=true").status_code == 422
    agent = client.post(url, json={"name": "eval:tools:auto", "source": "eval"}).json()
    path = f"{url}/{agent['id']}"
    assert client.patch(path, json={"name": "renamed"}).json()["is_eval"]
    conversation = client.post(f"{path}/conversations", json={"title": "test"}).json()
    page = client.get(url, params={"eval_only": True}).json()
    assert [row["id"] for row in page["items"]] == [agent["id"]]
    assert client.delete(path, params={"eval_only": True}).status_code == 204
    assert client.get(path).status_code == 404
    assert client.get(f"/api/v1/conversations/{conversation['id']}").status_code == 404
    assert client.get(f"{url}/{normal['id']}").status_code == 200

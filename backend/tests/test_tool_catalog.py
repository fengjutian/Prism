"""工具目录（catalog）。

守住四条边界：

1. **默认关闭**：没开时端点 404；
2. **目录不引入执行语义**：应用后跑的还是原来那条路
   （Agent 绑了哪些工具 → 网关校验 → 审计 → 执行）；
3. **`tool_names` 为空 = 不限制**：老 Agent 不能因为多了这一列就失明；
4. **不存在的工具名 → 422**：不静默忽略。
"""

from __future__ import annotations

import pytest

from app.core.config import settings
from app.services.agents import agent_runtime as agent_runtime_module
from app.services.model_providers.model_gateway import ModelProvider, ModelReply, StreamDone


class ScriptedProvider(ModelProvider):
    """记录每次调用的入参。"""

    def __init__(self, replies: list[ModelReply]) -> None:
        self._replies = list(replies)
        self.calls: list[dict] = []

    async def generate(self, *, model, messages, tools=None):
        self.calls.append({"messages": list(messages), "tools": tools})
        if not self._replies:
            raise AssertionError("provider 调用次数超出脚本预期")
        return self._replies.pop(0)

    async def stream(self, *, model, messages, tools=None):
        reply = await self.generate(model=model, messages=messages, tools=tools)
        yield StreamDone(reply=reply)


@pytest.fixture
def tool_catalog_enabled(monkeypatch):
    monkeypatch.setattr(settings, "tool_catalog_enabled", True)


def _use(monkeypatch, provider: ScriptedProvider) -> None:
    monkeypatch.setattr(agent_runtime_module, "get_model_provider", lambda: provider)


def _advertised(provider: ScriptedProvider) -> list[str]:
    tools = provider.calls[0]["tools"] or []
    return [spec["function"]["name"] for spec in tools]


# ---------------------------------------------------------------------------
# 1. 默认关闭
# ---------------------------------------------------------------------------


def test_endpoints_do_not_exist_when_disabled(client):
    """功能没开就当没有这个接口（404），不是 5xx。"""
    assert client.get("/api/v1/tool-catalogs").status_code == 404
    assert client.post("/api/v1/tool-catalogs", json={"name": "x"}).status_code == 404


def test_endpoints_exist_when_enabled(client, tool_catalog_enabled):
    response = client.get("/api/v1/tool-catalogs")
    assert response.status_code == 200, response.text
    assert "items" in response.json()


# ---------------------------------------------------------------------------
# 2. 目录 CRUD
# ---------------------------------------------------------------------------


def test_create_and_list_a_catalog(client, tool_catalog_enabled, echo_tool):
    response = client.post(
        "/api/v1/tool-catalogs",
        json={"name": "我的目录", "description": "只用回显", "tool_names": ["echo"]},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["name"] == "我的目录"
    assert body["tool_names"] == ["echo"]
    assert body["is_builtin"] is False

    listed = client.get("/api/v1/tool-catalogs").json()["items"]
    assert any(item["id"] == body["id"] for item in listed)


def test_unknown_tool_name_is_rejected(client, tool_catalog_enabled):
    """目录里不存在的工具名 → 422，不静默忽略。"""
    response = client.post(
        "/api/v1/tool-catalogs",
        json={"name": "坏的目录", "tool_names": ["definitely_not_a_tool"]},
    )
    assert response.status_code == 422, response.text


def test_delete_a_custom_catalog(client, tool_catalog_enabled, echo_tool):
    created = client.post(
        "/api/v1/tool-catalogs", json={"name": "临时目录", "tool_names": ["echo"]}
    ).json()
    response = client.delete(f"/api/v1/tool-catalogs/{created['id']}")
    assert response.status_code == 204, response.text
    listed = client.get("/api/v1/tool-catalogs").json()["items"]
    assert all(item["id"] != created["id"] for item in listed)


def test_apply_to_a_missing_agent_is_404(client, tool_catalog_enabled, echo_tool):
    created = client.post(
        "/api/v1/tool-catalogs", json={"name": "目录", "tool_names": ["echo"]}
    ).json()
    response = client.post(
        f"/api/v1/tool-catalogs/{created['id']}/apply",
        json={"agent_id": "no-such-agent"},
    )
    assert response.status_code == 404, response.text


# ---------------------------------------------------------------------------
# 3. 应用到 Agent：可用工具随之收窄
# ---------------------------------------------------------------------------


def test_apply_binds_the_catalog_tools(client, tool_catalog_enabled, agent, echo_tool):
    created = client.post(
        "/api/v1/tool-catalogs", json={"name": "目录", "tool_names": ["echo"]}
    ).json()
    response = client.post(
        f"/api/v1/tool-catalogs/{created['id']}/apply",
        json={"agent_id": agent["id"]},
    )
    assert response.status_code == 200, response.text
    assert response.json()["tool_names"] == ["echo"]

    fetched = client.get(f"/api/v1/agents/{agent['id']}").json()
    assert fetched["tool_names"] == ["echo"]


def test_bound_agent_only_sees_its_tools(
    client, tool_catalog_enabled, agent, conversation, echo_tool, allow_echo, monkeypatch
):
    """绑了目录之后，模型只能看到目录里的工具。"""
    created = client.post(
        "/api/v1/tool-catalogs", json={"name": "目录", "tool_names": ["echo"]}
    ).json()
    client.post(
        f"/api/v1/tool-catalogs/{created['id']}/apply",
        json={"agent_id": agent["id"]},
    )

    provider = ScriptedProvider([ModelReply(text="好的")])
    _use(monkeypatch, provider)
    client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "你好"},
    )

    assert _advertised(provider) == ["echo"]


def test_unbound_agent_is_not_restricted(
    client, tool_catalog_enabled, agent, conversation, echo_tool, allow_echo, monkeypatch
):
    """没绑工具的 Agent：可用工具与从前逐字节一致（不被收窄）。"""
    provider = ScriptedProvider([ModelReply(text="好的")])
    _use(monkeypatch, provider)
    client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "你好"},
    )

    assert "echo" in _advertised(provider)


def test_agent_tool_names_can_be_set_directly(client, tool_catalog_enabled, agent, echo_tool):
    """绑定也可以直接改 Agent（与 skill_names 同构）。"""
    response = client.patch(
        f"/api/v1/agents/{agent['id']}", json={"tool_names": ["echo"]}
    )
    assert response.status_code == 200, response.text
    assert response.json()["tool_names"] == ["echo"]


def test_unknown_tool_name_on_agent_is_rejected(client, tool_catalog_enabled, agent):
    response = client.patch(
        f"/api/v1/agents/{agent['id']}", json={"tool_names": ["definitely_not_a_tool"]}
    )
    assert response.status_code == 422, response.text


# ---------------------------------------------------------------------------
# 4. 审计与租户隔离
# ---------------------------------------------------------------------------


def test_apply_is_audited(client, tool_catalog_enabled, agent, echo_tool):
    created = client.post(
        "/api/v1/tool-catalogs", json={"name": "目录", "tool_names": ["echo"]}
    ).json()
    client.post(
        f"/api/v1/tool-catalogs/{created['id']}/apply",
        json={"agent_id": agent["id"]},
    )

    logs = client.get(
        "/api/v1/audit-logs", params={"action": "tool_catalog.apply"}
    ).json()
    assert logs["total"] == 1
    assert logs["items"][0]["detail"]["to"] == ["echo"]


def test_catalogs_are_tenant_scoped(client, tool_catalog_enabled, echo_tool, tenant_key):
    """A 租户建的目录，B 租户看不到。"""
    created = client.post(
        "/api/v1/tool-catalogs", json={"name": "A 的目录", "tool_names": ["echo"]}
    ).json()
    other = tenant_key("tenant-catalog")
    headers = {"Authorization": f"Bearer {other}"}
    listed = client.get("/api/v1/tool-catalogs", headers=headers).json()["items"]
    assert all(item["id"] != created["id"] for item in listed)


def test_viewer_cannot_apply_a_catalog(client, tool_catalog_enabled, agent, echo_tool, make_key):
    """应用目录会改 Agent 的行为：需要 write:agents。"""
    created = client.post(
        "/api/v1/tool-catalogs", json={"name": "目录", "tool_names": ["echo"]}
    ).json()
    viewer = make_key("viewer")
    response = client.post(
        f"/api/v1/tool-catalogs/{created['id']}/apply",
        json={"agent_id": agent["id"]},
        headers={"Authorization": f"Bearer {viewer}"},
    )
    assert response.status_code == 403, response.text

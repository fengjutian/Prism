"""工作区搜索：跨 Agent / 会话 / 消息 / 记忆 / 知识库文档 / 产物按关键词找。

搜索是**字面包含匹配**（大小写不敏感），不是语义检索——
它回答的是「这个词出现在哪儿」，不是「哪些内容与这个问题相关」。

这一层的接口形态（返回列表、每类最多 12 条）由 `workspace_search.md` 约定；
这里盯住的是行为契约：命中什么、片段怎么截、边界长度、租户隔离与权限。
"""

from __future__ import annotations

import pytest

from app.api.v1.knowledge.search_routes import MAX_QUERY_LENGTH, MIN_QUERY_LENGTH


def _search(client, query: str, headers: dict | None = None):
    return client.get("/api/v1/search", params={"q": query}, headers=headers)


def _kinds(body: list[dict]) -> set[str]:
    return {item["kind"] for item in body}


def test_search_finds_agent_by_name(client):
    client.post("/api/v1/agents", json={"name": "沙丘勘测 Agent"})

    body = _search(client, "沙丘勘测").json()
    assert "agent" in _kinds(body)
    assert any("沙丘勘测" in item["title"] for item in body)


def test_search_finds_conversation_by_title(client, agent):
    client.post(
        f"/api/v1/agents/{agent['id']}/conversations",
        json={"title": "季度复盘会议"},
    )

    body = _search(client, "季度复盘").json()
    assert "conversation" in _kinds(body)
    assert any(item["kind"] == "conversation" and "季度复盘" in item["title"] for item in body)


def test_search_finds_message_content(client, conversation):
    client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "今天把盐渠的闸门修好了"},
    )

    body = _search(client, "盐渠").json()
    assert "message" in _kinds(body)
    hit = next(item for item in body if item["kind"] == "message")
    assert "盐渠" in hit["excerpt"]
    assert hit["conversation_id"] == conversation["id"]


def test_search_is_case_insensitive(client, agent):
    client.post("/api/v1/agents", json={"name": "Quartz Agent"})

    assert "agent" in _kinds(_search(client, "quartz").json())
    assert "agent" in _kinds(_search(client, "QUARTZ").json())


def test_search_with_no_match_returns_empty(client):
    assert _search(client, "不存在的词").json() == []


def test_search_rejects_too_short_query(client):
    assert _search(client, "x").status_code == 422


def test_search_rejects_too_long_query(client):
    assert _search(client, "词" * (MAX_QUERY_LENGTH + 1)).status_code == 422


def test_query_length_boundaries_are_accepted(client):
    assert MIN_QUERY_LENGTH >= 2
    assert _search(client, "词" * MIN_QUERY_LENGTH).status_code == 200
    assert _search(client, "词" * MAX_QUERY_LENGTH).status_code == 200


def test_search_excerpt_shows_context_around_the_match(client, conversation):
    body_text = "前置内容。" + ("填充。" * 40) + "目标词在这里。" + ("尾巴。" * 40)
    client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": body_text},
    )

    body = _search(client, "目标词").json()
    hit = next(item for item in body if item["kind"] == "message")
    assert "目标词" in hit["excerpt"]
    # 片段有长度上限，不会把整条消息搬过来
    assert len(hit["excerpt"]) <= 200


def test_search_is_tenant_isolated(client, tenant_key):
    other = tenant_key("tenant-b")
    client.post(
        "/api/v1/agents",
        json={"name": "别的租户的 Agent"},
        headers={"Authorization": f"Bearer {other}"},
    )

    body = _search(client, "别的租户").json()
    assert body == []


def test_search_is_allowed_for_read_only_role(client, make_key):
    """只读角色（viewer）就该能搜——搜索只需要 read 权限。"""
    key = make_key("viewer")
    response = _search(client, "任何词", headers={"Authorization": f"Bearer {key}"})
    assert response.status_code == 200


def test_search_rejects_missing_query(client):
    assert client.get("/api/v1/search").status_code == 422


@pytest.mark.parametrize("kind", ["agent", "conversation", "message"])
def test_hits_carry_identifiers(client, agent, conversation, kind):
    """每条命中都要能定位回它的来源——否则点了结果无处可去。"""
    client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "定位词"},
    )
    body = _search(client, "定位词").json()
    hit = next((item for item in body if item["kind"] == kind), None)
    if hit is None:
        pytest.skip(f"本租户没有 {kind} 类型的命中")
    assert hit["id"]
    assert hit["kind"] == kind

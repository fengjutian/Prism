"""全局搜索：跨会话、消息、Agent、工具、知识库。

要守住的性质：
1. **能搜到**——字面命中不能漏（子串匹配，不是分词）。
2. **搜不到别的租户**——隔离靠 ORM 层，不是靠每条查询手写条件。
3. **不装作搜全了**——结果有上限时 `truncated=True`。
4. **通配符不当通配符用**——搜 `%` 不该变成"匹配所有"。
"""

from __future__ import annotations

import pytest

from app.services.search import MAX_LIMIT, MIN_QUERY_LENGTH


def _h(raw: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {raw}"}


def _search(client, q: str, headers: dict | None = None, **params):
    # headers 必须真的作为请求头传出去：塞进 params 只会变成查询参数，
    # 那样测的就不是"用 B 的身份搜"，而是"用默认租户搜"——隔离测试会假绿。
    return client.get("/api/v1/search", params={"q": q, **params}, headers=headers)


def _kinds(body: dict) -> set[str]:
    return {hit["kind"] for hit in body["hits"]}


def test_search_finds_message_content(client, conversation):
    client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "数据库连接池超时了，需要调大 max_connections"},
    )

    body = _search(client, "连接池").json()
    assert body["total"] >= 1
    hit = next(item for item in body["hits"] if item["kind"] == "message")
    assert "连接池" in hit["snippet"]
    assert hit["conversation_id"] == conversation["id"]


def test_search_finds_conversation_title(client, conversation, agent):
    titled = client.post(
        f"/api/v1/agents/{agent['id']}/conversations", json={"title": "季度复盘会"}
    ).json()

    body = _search(client, "季度复盘").json()
    assert any(
        hit["kind"] == "conversation" and hit["id"] == titled["id"] for hit in body["hits"]
    )


def test_search_finds_agent_and_tool(client):
    client.post("/api/v1/tools", json={"name": "invoice_tool", "description": "开票工具"})
    client.post("/api/v1/agents", json={"name": "invoice_agent", "description": "开票助手"})

    body = _search(client, "invoice").json()
    kinds = _kinds(body)
    assert "tool" in kinds
    assert "agent" in kinds


def test_search_finds_knowledge_document(client):
    base = client.post("/api/v1/knowledge-bases", json={"name": "制度库"}).json()
    client.post(
        f"/api/v1/knowledge-bases/{base['id']}/documents",
        json={"name": "报销标准.md", "content": "差旅费每天最高 300 元。"},
    )

    body = _search(client, "报销").json()
    kinds = _kinds(body)
    assert "knowledge_document" in kinds
    hit = next(item for item in body["hits"] if item["kind"] == "knowledge_document")
    assert hit["knowledge_base_id"] == base["id"]
    assert "300" in hit["snippet"]


def test_search_is_case_insensitive(client, conversation):
    client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "TimeoutError raised"},
    )
    body = _search(client, "timeouterror").json()
    assert any(hit["kind"] == "message" for hit in body["hits"])


def test_search_snippet_shows_context_around_match(client, conversation):
    filler = "前置内容。" * 40
    client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": f"{filler}关键结论在这里{filler}"},
    )
    body = _search(client, "关键结论").json()
    hit = next(item for item in body["hits"] if item["kind"] == "message")
    assert "关键结论" in hit["snippet"]
    # 片段不是整篇
    assert len(hit["snippet"]) < len(filler) * 2


def test_search_with_no_match_returns_empty(client, conversation):
    client.post(
        f"/api/v1/conversations/{conversation['id']}/messages", json={"content": "无关内容"}
    )
    body = _search(client, "绝不存在的词").json()
    assert body["total"] == 0
    assert body["hits"] == []
    assert body["truncated"] is False


def test_search_rejects_too_short_query(client):
    response = _search(client, "x")
    assert response.status_code == 422


def test_search_rejects_unknown_scope(client):
    response = _search(client, "正常词", scope="nowhere")
    assert response.status_code == 422


def test_search_limit_is_bounded(client):
    assert _search(client, "正常词", limit=MAX_LIMIT + 1).status_code == 422
    assert _search(client, "正常词", limit=0).status_code == 422


def test_search_scope_limits_which_kinds_are_returned(client, conversation):
    client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "限定范围的关键词"},
    )
    body = _search(client, "限定范围", scope="messages").json()
    assert _kinds(body) <= {"message"}


def test_search_reports_truncated_when_merged_results_exceed_limit(client, conversation, agent):
    """多个范围各自都没超上限，但合并后超了——这时也要说"还有更多"。

    这一条专门盯住「合并后超上限」那条分支：每个范围单独看都没截断，
    所以 `truncated` 只可能来自合并那一步。
    """
    for index in range(3):
        client.post(
            f"/api/v1/agents/{agent['id']}/conversations",
            json={"title": f"重复标题 {index}"},
        )
    client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "重复标题 的消息"},
    )

    body = _search(client, "重复标题", scope="all", limit=2).json()
    assert body["total"] == 2
    assert body["truncated"] is True


def test_search_reports_truncated_when_one_scope_exceeds_its_cap(client, conversation):
    """单个范围自己就超了候选上限（limit 越小，单类候选上限也越小）。"""
    for index in range(4):
        client.post(
            f"/api/v1/conversations/{conversation['id']}/messages",
            json={"content": f"重复关键词 {index}"},
        )
    body = _search(client, "重复关键词", scope="messages", limit=1).json()
    assert body["truncated"] is True
    assert body["total"] == 1


def test_search_is_tenant_isolated(client, tenant_key):
    key_a, key_b = tenant_key("tenant-a"), tenant_key("tenant-b")

    agent_a = client.post("/api/v1/agents", json={"name": "机密agent"}, headers=_h(key_a)).json()
    conv_a = client.post(
        f"/api/v1/agents/{agent_a['id']}/conversations",
        json={"title": "机密会话"},
        headers=_h(key_a),
    ).json()
    client.post(
        f"/api/v1/conversations/{conv_a['id']}/messages",
        json={"content": "机密内容不该被搜到"},
        headers=_h(key_a),
    )

    body = _search(client, "机密", headers=_h(key_b)).json()
    assert body["total"] == 0
    # A 自己搜得到
    own = _search(client, "机密", headers=_h(key_a)).json()
    assert own["total"] >= 1


def test_wildcard_in_query_is_escaped(client, conversation):
    """搜 `%` 不该变成"匹配所有"。

    关键词要够长（≥2 字符）才进到检索，所以用「普通%」这种：转义后只匹配
    字面的「普通%」；不转义的话 `%` 是通配符，「普通内容」也会被命中。
    """
    client.post(
        f"/api/v1/conversations/{conversation['id']}/messages", json={"content": "普通内容"}
    )
    body = _search(client, "普通%").json()
    assert body["total"] == 0


def test_underscore_in_query_is_escaped(client, conversation):
    """`_` 在 LIKE 里也是单字符通配符。"""
    client.post(
        f"/api/v1/conversations/{conversation['id']}/messages", json={"content": "普通内容"}
    )
    body = _search(client, "普通_").json()
    assert body["total"] == 0


def test_escaped_wildcard_still_matches_literal(client, conversation):
    """转义不能过头：真的带 % 的内容还得能搜到。"""
    client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "折扣 90% 的活动"},
    )
    body = _search(client, "90%").json()
    assert body["total"] >= 1


# ---------------------------------------------------------------------------
# 服务层
# ---------------------------------------------------------------------------


def test_service_rejects_short_query():

    from app.services.search import search

    with pytest.raises(ValueError):
        search(None, query="x")  # type: ignore[arg-type]


def test_min_query_length_is_at_least_two():
    assert MIN_QUERY_LENGTH >= 2

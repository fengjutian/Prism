"""审计视图：筛选、动作清单、链校验。

要守住的性质：

1. **按前缀筛**——动作名有几十种，按前缀才能一次看全一族。
2. **通配符不当通配符用**——搜 `%` 不该变成"匹配所有"。这是审计查询里
   最容易出事的地方：审计记录本身可能很敏感，筛串被当通配符会让人
   误以为"精确匹配到了什么"，实际是全量倒出来了。
3. **链校验在界面上能看到**——合规最关心的"记录有没有被改过"。
4. **租户隔离**。
"""

from __future__ import annotations

import pytest
from sqlalchemy import text

from app.db.session import SessionLocal, engine


def _logs(client, **params) -> list[dict]:
    response = client.get("/api/v1/audit-logs", params=params)
    assert response.status_code == 200, response.text
    return response.json()["items"]


def _make_tools(client, count: int = 3) -> None:
    for index in range(count):
        response = client.post("/api/v1/tools", json={"name": f"tool-{index}"})
        assert response.status_code == 201, response.text


def _insert_audit(actor: str, action: str = "tool.invoke", resource: str = "tool:x") -> None:
    """直接插一条指定操作者的审计记录。

    走 ORM 造不出「非 key 的操作者」——平台里的审计操作者要么是密钥，
    要么是 Agent（agent_actor）。直接插行最省事，也不用真跑一次工具调用。

    `seq` 留空 → 算「历史未链接行」，不影响哈希链校验的结论。
    """
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO audit_logs (id, tenant_id, seq, prev_hash, entry_hash, "
                "actor, action, resource, created_at) "
                "VALUES (:id, 'default', NULL, NULL, NULL, :actor, :action, :resource, "
                "CURRENT_TIMESTAMP)"
            ),
            {
                "id": f"inserted-{actor}-{action}",
                "actor": actor,
                "action": action,
                "resource": resource,
            },
        )


# ---------------------------------------------------------------------------
# 筛选
# ---------------------------------------------------------------------------


def test_action_filter_matches_a_prefix(client):
    _make_tools(client, 2)
    client.post("/api/v1/agents", json={"name": "混进来的 Agent"})

    items = _logs(client, action="tool.")
    assert items
    assert all(item["action"].startswith("tool.") for item in items)
    # 别的动作不该混进来（否则"筛选"就名不副实）
    assert not any(item["action"] == "agent.create" for item in items)


def test_action_filter_with_a_full_name_still_works(client):
    _make_tools(client, 1)

    items = _logs(client, action="tool.register")
    assert len(items) == 1
    assert items[0]["action"] == "tool.register"


def test_percent_is_not_a_wildcard(client):
    """搜 `%` 不能变成"匹配所有"。"""
    _make_tools(client, 2)

    items = _logs(client, action="%")
    assert items == []


def test_underscore_is_not_a_wildcard(client):
    """`_` 在 LIKE 里是单字符通配符；转义掉，否则 `tool_invoke` 会命中 `tool.invoke`。"""
    _make_tools(client, 2)

    assert _logs(client, action="tool_invoke") == []


def test_backslash_is_not_an_escape_injection(client):
    _make_tools(client, 1)

    # 末尾的反斜杠不该把整个查询变成"匹配所有"
    assert _logs(client, action="\\") == []


def test_resource_filter_matches_a_prefix(client):
    _make_tools(client, 2)

    items = _logs(client, resource="tool:tool-1")
    assert len(items) == 1
    assert items[0]["resource"] == "tool:tool-1"


def test_actor_filter_matches_a_prefix(client):
    _make_tools(client, 1)
    # 别的操作者（Agent 代行）不该被 key: 前缀匹配捞进来
    _insert_audit("agent:other")

    items = _logs(client, actor="key:")
    assert items
    assert all(item["actor"].startswith("key:") for item in items)
    assert not any(item["actor"] == "agent:other" for item in items)


def test_run_id_filter_is_exact(client):
    """run_id 是 id，不是前缀。"""
    _make_tools(client, 2)

    assert _logs(client, run_id="run-1") == []
    assert _logs(client, run_id="nope") == []


def test_filters_combine(client):
    _make_tools(client, 2)

    items = _logs(client, action="tool.", actor="key:")
    assert items
    assert all(item["action"].startswith("tool.") for item in items)

    # 加上一个匹配不上的条件就该空了
    assert _logs(client, action="tool.", actor="nobody:") == []


def test_pagination_reports_the_full_total(client):
    _make_tools(client, 3)

    page = client.get("/api/v1/audit-logs", params={"limit": 2}).json()
    assert page["total"] >= 3
    assert len(page["items"]) == 2

    second = client.get("/api/v1/audit-logs", params={"limit": 2, "offset": 2}).json()
    assert second["total"] == page["total"]
    first_ids = {item["id"] for item in page["items"]}
    second_ids = {item["id"] for item in second["items"]}
    assert not (first_ids & second_ids)


# ---------------------------------------------------------------------------
# 动作清单
# ---------------------------------------------------------------------------


def test_actions_endpoint_lists_distinct_actions(client):
    _make_tools(client, 2)
    client.post("/api/v1/agents", json={"name": "清单用 Agent"})

    actions = client.get("/api/v1/audit-logs/actions").json()
    assert "tool.register" in actions
    assert "agent.create" in actions
    assert actions == sorted(actions)
    assert len(actions) == len(set(actions))


def test_agent_changes_are_audited(client):
    """Agent 的增删改必须可追溯：谁改了 Agent 的 prompt 是合规问题。"""
    agent = client.post("/api/v1/agents", json={"name": "被审计的 Agent"}).json()
    client.patch(f"/api/v1/agents/{agent['id']}", json={"system_prompt": "改过的 prompt"})

    actions = client.get("/api/v1/audit-logs/actions").json()
    assert "agent.create" in actions
    assert "agent.update" in actions

    updates = _logs(client, action="agent.update")
    assert updates
    # 只记改了哪些字段，不记值：审计里不该躺着完整的 prompt 正文
    assert updates[0]["detail"] == {"changed_fields": ["system_prompt"]}


def test_agent_deletion_is_audited(client):
    agent = client.post("/api/v1/agents", json={"name": "待删除的 Agent"}).json()
    assert client.delete(f"/api/v1/agents/{agent['id']}").status_code == 204

    deletions = _logs(client, action="agent.delete")
    assert deletions
    assert deletions[0]["resource"] == f"agent:{agent['id']}"


def test_actions_endpoint_is_empty_without_records(client):
    assert client.get("/api/v1/audit-logs/actions").json() == []


# ---------------------------------------------------------------------------
# 链校验
# ---------------------------------------------------------------------------


def test_verify_reports_a_valid_chain(client):
    _make_tools(client, 3)

    report = client.get("/api/v1/audit-logs/verify").json()
    assert report["valid"] is True
    assert report["checked"] >= 3
    assert report["broken_at"] is None


def test_verify_reports_a_broken_chain(client):
    """界面上必须能看出"记录被改过"，而且要指出断在第几条。"""
    _make_tools(client, 3)
    with SessionLocal() as db:
        row = db.execute(
            text("SELECT id FROM audit_logs WHERE tenant_id='default' ORDER BY seq")
        ).fetchall()[1]

    # 绕过 ORM 直接改内容（模拟有人动了数据库）
    with engine.begin() as connection:
        connection.execute(
            text("UPDATE audit_logs SET reason = 'tampered' WHERE id = :id"),
            {"id": row[0]},
        )

    report = client.get("/api/v1/audit-logs/verify").json()
    assert report["valid"] is False
    assert report["broken_at"] == 2
    assert report["reason"]


# ---------------------------------------------------------------------------
# 隔离
# ---------------------------------------------------------------------------


def test_audit_list_is_tenant_scoped(client, tenant_key):
    _make_tools(client, 2)

    other = tenant_key("tenant-audit-b")
    headers = {"Authorization": f"Bearer {other}"}
    assert client.get("/api/v1/audit-logs", headers=headers).json()["total"] == 0
    assert client.get("/api/v1/audit-logs/actions", headers=headers).json() == []


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 500}])
def test_page_bounds_are_enforced(client, params):
    assert client.get("/api/v1/audit-logs", params=params).status_code == 422

"""会话分叉：整段复制、按消息切分、边界。"""

from app.db.session import SessionLocal
from app.models.entities import Conversation


def _seed(client, conversation) -> list[dict]:
    """造 4 条消息（2 轮），返回消息列表。"""
    for text in ("第一问", "再问一句"):
        response = client.post(f"/api/v1/conversations/{conversation['id']}/messages", json={"content": text})
        assert response.status_code == 200, response.text
    return client.get(f"/api/v1/conversations/{conversation['id']}/messages").json()["items"]


def _fork(client, conversation_id: str, **body):
    return client.post(f"/api/v1/conversations/{conversation_id}/fork", json=body)


# ---------------------------------------------------------------------------
# 整段分叉
# ---------------------------------------------------------------------------


def test_edit_branch_excludes_original_prompt_and_later_messages(client, conversation):
    messages = _seed(client, conversation)
    url = f"/api/v1/conversations/{conversation['id']}/fork?before=true"
    for index in (0, 2):
        result = client.post(url, json={"up_to_message_id": messages[index]["id"]})
        assert result.status_code == 201, result.text
        assert result.json()["messages"] == index
        target = result.json()["conversation"]["id"]
        items = client.get(f"/api/v1/conversations/{target}/messages").json()["items"]
        assert [m["content"] for m in items] == [m["content"] for m in messages[:index]]
    assert client.post(url, json={}).status_code == 422
    assert len(client.get(f"/api/v1/conversations/{conversation['id']}/messages").json()["items"]) == 4


def test_full_fork_copies_everything(client, agent, conversation):
    messages = _seed(client, conversation)
    assert len(messages) == 4

    response = _fork(client, conversation["id"])
    assert response.status_code == 201, response.text

    body = response.json()
    assert body["messages"] == 4
    assert body["conversation"]["id"] != conversation["id"]
    assert body["conversation"]["agent_id"] == agent["id"]
    assert body["conversation"]["title"].startswith("【分支1】")

    copied = client.get(f"/api/v1/conversations/{body['conversation']['id']}/messages").json()
    assert copied["total"] == 4
    # 内容与顺序一致，但 id 是新的
    assert [item["content"] for item in copied["items"]] == [item["content"] for item in messages]
    assert {item["id"] for item in copied["items"]}.isdisjoint({item["id"] for item in messages})


def test_fork_copies_mode(client, agent, conversation):
    client.patch(f"/api/v1/conversations/{conversation['id']}", json={"mode": "plan"})
    body = _fork(client, conversation["id"]).json()
    assert body["conversation"]["mode"] == "plan"


def test_fork_counts_legacy_and_new_markers(client, conversation):
    url = f"/api/v1/conversations/{conversation['id']}"
    client.patch(url, json={"title": "网站复刻 (分支) (分支)"})
    first = _fork(client, conversation["id"]).json()["conversation"]
    second = _fork(client, first["id"]).json()["conversation"]
    assert first["title"] == "【分支3】网站复刻"
    assert second["title"] == "【分支4】网站复刻"


def test_fork_keeps_counting_past_title_limit(client, conversation):
    url = f"/api/v1/conversations/{conversation['id']}"
    client.patch(url, json={"title": "【分支】" * 49 + "网站复刻"})
    first = _fork(client, conversation["id"]).json()["conversation"]
    second = _fork(client, first["id"]).json()["conversation"]
    assert first["title"] == "【分支50】网站复刻"
    assert second["title"] == "【分支51】网站复刻"


def test_sibling_forks_get_distinct_numbers(client, conversation):
    first = _fork(client, conversation["id"]).json()["conversation"]
    second = _fork(client, conversation["id"]).json()["conversation"]
    assert first["title"].startswith("【分支1】")
    assert second["title"].startswith("【分支2】")


def test_fork_accepts_custom_title(client, conversation):
    body = _fork(client, conversation["id"], title="另一条路").json()
    assert body["conversation"]["title"] == "另一条路"


def test_fork_of_empty_conversation(client, conversation):
    body = _fork(client, conversation["id"]).json()
    assert body["messages"] == 0
    assert client.get(f"/api/v1/conversations/{body['conversation']['id']}/messages").json()["total"] == 0


# ---------------------------------------------------------------------------
# 按消息切分
# ---------------------------------------------------------------------------


def test_fork_up_to_first_message(client, conversation):
    messages = _seed(client, conversation)

    body = _fork(client, conversation["id"], up_to_message_id=messages[0]["id"]).json()
    assert body["messages"] == 1

    copied = client.get(f"/api/v1/conversations/{body['conversation']['id']}/messages").json()
    assert copied["total"] == 1
    assert copied["items"][0]["content"] == messages[0]["content"]


def test_fork_up_to_middle_message(client, conversation):
    messages = _seed(client, conversation)

    body = _fork(client, conversation["id"], up_to_message_id=messages[2]["id"]).json()
    assert body["messages"] == 3

    copied = client.get(f"/api/v1/conversations/{body['conversation']['id']}/messages").json()
    assert [item["content"] for item in copied["items"]] == [item["content"] for item in messages[:3]]


def test_partial_fork_drops_summary(client, conversation):
    """切点落在摘要覆盖范围中间时，不能沿用旧摘要。"""
    _seed(client, conversation)
    with SessionLocal() as db:
        row = db.get(Conversation, conversation["id"])
        row.summary = "旧摘要"
        row.summary_message_count = 2
        db.commit()

    messages = client.get(f"/api/v1/conversations/{conversation['id']}/messages").json()["items"]
    partial = _fork(client, conversation["id"], up_to_message_id=messages[0]["id"]).json()
    assert partial["conversation"]["mode"] == conversation["mode"]

    with SessionLocal() as db:
        fork = db.get(Conversation, partial["conversation"]["id"])
        assert fork.summary is None
        assert fork.summary_message_count == 0


def test_full_fork_keeps_summary(client, conversation):
    _seed(client, conversation)
    with SessionLocal() as db:
        row = db.get(Conversation, conversation["id"])
        row.summary = "旧摘要"
        row.summary_message_count = 2
        db.commit()

    body = _fork(client, conversation["id"]).json()
    with SessionLocal() as db:
        fork = db.get(Conversation, body["conversation"]["id"])
        assert fork.summary == "旧摘要"
        assert fork.summary_message_count == 2


# ---------------------------------------------------------------------------
# 边界
# ---------------------------------------------------------------------------


def test_fork_with_message_from_other_conversation(client, agent, conversation):
    other = client.post(f"/api/v1/agents/{agent['id']}/conversations", json={}).json()
    other_messages = _seed(client, other)

    response = _fork(client, conversation["id"], up_to_message_id=other_messages[0]["id"])
    assert response.status_code == 404


def test_fork_missing_conversation(client):
    assert _fork(client, "missing").status_code == 404


def test_fork_requires_permission(client, conversation, make_key):
    viewer = make_key("viewer")
    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/fork",
        json={},
        headers={"Authorization": f"Bearer {viewer}"},
    )
    assert response.status_code == 403


def test_fork_is_tenant_scoped(client, conversation, tenant_key):
    other = tenant_key("tenant-b")
    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/fork",
        json={},
        headers={"Authorization": f"Bearer {other}"},
    )
    assert response.status_code == 404


def test_fork_is_audited(client, conversation):
    _fork(client, conversation["id"])
    logs = client.get("/api/v1/audit-logs", params={"action": "conversation.fork"}).json()
    assert logs["total"] == 1


def test_fork_does_not_modify_source(client, conversation):
    messages = _seed(client, conversation)
    _fork(client, conversation["id"], up_to_message_id=messages[1]["id"])

    source = client.get(f"/api/v1/conversations/{conversation['id']}/messages").json()
    assert source["total"] == len(messages)

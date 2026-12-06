"""用户组与按组资源共享（V1.2 P1）。

覆盖的语义边界：

- 组管理要 `write:members`；`viewer` 只能读组名（共享面板要用）；
- 共享是**加法**：没有共享时判定与之前逐字节一致；
- `use` 蕴含 `read`，但不等于 `write`——被共享者能开会话、发消息，
  不能改 Agent 配置；
- 移出组、删组、删 Agent 之后授权必须立刻失效（不靠任何缓存或后台回收）。
"""

from __future__ import annotations

from app.db.session import SessionLocal
from app.models.entities import ResourceGrant
from app.services.identity.api_keys import ApiKeyService


def _h(raw: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {raw}"}


def _key(name: str, role: str = "developer") -> str:
    """按固定名字签发密钥：自动建档的 user.display_name 就是这个名字。"""
    with SessionLocal() as db:
        _, raw = ApiKeyService(db).create(name=name, role=role)
    return raw


def _user_id(client, display_name: str) -> str:
    response = client.get("/api/v1/users")
    assert response.status_code == 200, response.text
    for user in response.json():
        if user["display_name"] == display_name:
            return user["id"]
    raise AssertionError(f"没有找到用户 {display_name}")


def _create_agent(client, headers: dict[str, str], name: str) -> dict:
    response = client.post("/api/v1/agents", json={"name": name}, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


def _owner_rule(client, action: str) -> None:
    response = client.post(
        "/api/v1/abac/rules",
        json={
            "name": f"owner-{action}",
            "effect": "allow",
            "resource_type": "agent",
            "action": action,
            "subject_roles": ["developer"],
            "match": {"owner_id": "$subject.user_id"},
        },
    )
    assert response.status_code == 201, response.text


def _create_group(client, name: str, user_ids: list[str]) -> dict:
    response = client.post("/api/v1/user-groups", json={"name": name, "description": "测试组"})
    assert response.status_code == 201, response.text
    group = response.json()
    response = client.put(
        f"/api/v1/user-groups/{group['id']}/members",
        json={"user_ids": user_ids},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _share(client, agent_id: str, group_id: str, permission: str = "use") -> dict:
    response = client.put(
        f"/api/v1/agents/{agent_id}/access",
        json={"grants": [{"group_id": group_id, "permission": permission}]},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_group_management_requires_write_members(client, make_key):
    developer = _h(make_key("developer"))
    viewer = _h(make_key("viewer"))

    denied = client.post("/api/v1/user-groups", json={"name": "研发组"}, headers=developer)
    assert denied.status_code == 403

    # 读组名是共享面板的前提：viewer 也能读，但看不到成员以外的任何管理入口。
    assert client.get("/api/v1/user-groups", headers=viewer).status_code == 200


def test_duplicate_group_name_is_conflict(client):
    first = client.post("/api/v1/user-groups", json={"name": "工程组"})
    assert first.status_code == 201, first.text
    second = client.post("/api/v1/user-groups", json={"name": "工程组"})
    assert second.status_code == 409


def test_unknown_member_is_rejected(client):
    group = client.post("/api/v1/user-groups", json={"name": "空组"}).json()
    response = client.put(
        f"/api/v1/user-groups/{group['id']}/members",
        json={"user_ids": ["user-does-not-exist"]},
    )
    assert response.status_code == 422


def test_read_grant_does_not_allow_starting_a_conversation(client):
    alice = _key("alice-dev")
    bob = _key("bob-dev")
    agent = _create_agent(client, _h(alice), "alice-agent")
    _owner_rule(client, "read")
    _owner_rule(client, "write")

    group = _create_group(client, "只读组", [_user_id(client, "bob-dev")])
    _share(client, agent["id"], group["id"], permission="read")

    # 能看，但不能开会话——`read` 不是 `use`。
    assert client.get(f"/api/v1/agents/{agent['id']}", headers=_h(bob)).status_code == 200
    created = client.post(
        f"/api/v1/agents/{agent['id']}/conversations",
        json={"title": "bob 的会话"},
        headers=_h(bob),
    )
    assert created.status_code == 403
    # 也不能改配置。
    patched = client.patch(
        f"/api/v1/agents/{agent['id']}",
        json={"description": "被共享者改的"},
        headers=_h(bob),
    )
    assert patched.status_code == 403


def test_use_grant_allows_chat_but_not_config_edit(client):
    alice = _key("alice-dev")
    bob = _key("bob-dev")
    agent = _create_agent(client, _h(alice), "共享给 bot 的 agent")
    _owner_rule(client, "read")
    _owner_rule(client, "write")

    bob_user = _user_id(client, "bob-dev")
    group = _create_group(client, "客服组", [bob_user])
    access = _share(client, agent["id"], group["id"], permission="use")
    assert access["my_permission"] is None  # 共享人不是组员

    # 被共享者能看到，能开会话、能发消息。
    assert client.get(f"/api/v1/agents/{agent['id']}", headers=_h(bob)).status_code == 200
    conversation = client.post(
        f"/api/v1/agents/{agent['id']}/conversations",
        json={"title": "客服会话"},
        headers=_h(bob),
    )
    assert conversation.status_code == 201, conversation.text
    message = client.post(
        f"/api/v1/conversations/{conversation.json()['id']}/messages",
        json={"content": "你好"},
        headers=_h(bob),
    )
    assert message.status_code == 200, message.text

    # 但改 Agent 配置仍被拒绝：`use` 不是 `write`。
    patched = client.patch(
        f"/api/v1/agents/{agent['id']}",
        json={"system_prompt": "被你改掉了"},
        headers=_h(bob),
    )
    assert patched.status_code == 403

    # 列表里也能看到它（共享不会让「我的工作区」里凭空多出别人的全部 Agent）。
    listed = client.get("/api/v1/agents", headers=_h(bob))
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()["items"]] == [agent["id"]]


def test_removing_member_revokes_access(client):
    alice = _key("alice-dev")
    bob = _key("bob-dev")
    agent = _create_agent(client, _h(alice), "alice-agent")
    _owner_rule(client, "read")
    _owner_rule(client, "write")

    bob_user = _user_id(client, "bob-dev")
    group = _create_group(client, "临时组", [bob_user])
    _share(client, agent["id"], group["id"], permission="use")
    assert client.get(f"/api/v1/agents/{agent['id']}", headers=_h(bob)).status_code == 200

    cleared = client.put(f"/api/v1/user-groups/{group['id']}/members", json={"user_ids": []})
    assert cleared.status_code == 200
    assert cleared.json()["members"] == []

    assert client.get(f"/api/v1/agents/{agent['id']}", headers=_h(bob)).status_code == 403
    denied = client.post(
        f"/api/v1/agents/{agent['id']}/conversations",
        json={},
        headers=_h(bob),
    )
    assert denied.status_code == 403


def test_deleting_group_revokes_grants(client):
    alice = _key("alice-dev")
    bob = _key("bob-dev")
    agent = _create_agent(client, _h(alice), "alice-agent")
    _owner_rule(client, "read")

    group = _create_group(client, "被删的组", [_user_id(client, "bob-dev")])
    _share(client, agent["id"], group["id"], permission="read")
    assert client.get(f"/api/v1/agents/{agent['id']}", headers=_h(bob)).status_code == 200

    assert client.delete(f"/api/v1/user-groups/{group['id']}").status_code == 204
    assert client.get(f"/api/v1/agents/{agent['id']}", headers=_h(bob)).status_code == 403
    with SessionLocal() as db:
        assert db.query(ResourceGrant).filter(ResourceGrant.group_id == group["id"]).count() == 0


def test_sharing_requires_write_on_the_agent(client):
    alice = _key("alice-dev")
    bob = _key("bob-dev")
    agent = _create_agent(client, _h(alice), "alice-agent")
    _owner_rule(client, "read")
    _owner_rule(client, "write")

    group = _create_group(client, "随便一个组", [])
    response = client.put(
        f"/api/v1/agents/{agent['id']}/access",
        json={"grants": [{"group_id": group["id"], "permission": "use"}]},
        headers=_h(bob),
    )
    assert response.status_code == 403


def test_viewer_cannot_rewrite_agent_grants(client, make_key):
    """共享清单是写操作：viewer 即使没有任何 ABAC 规则也不许改。"""
    viewer = make_key("viewer")
    agent = _create_agent(client, client.headers, "admin-agent")
    group = _create_group(client, "某个组", [])

    response = client.put(
        f"/api/v1/agents/{agent['id']}/access",
        json={"grants": [{"group_id": group["id"], "permission": "use"}]},
        headers=_h(viewer),
    )
    assert response.status_code == 403

    # 原有共享（空）没有被清掉/改写
    read = client.get(f"/api/v1/agents/{agent['id']}/access", headers=client.headers)
    assert read.status_code == 200
    assert read.json()["grants"] == []


def test_agent_delete_cleans_grants(client):
    agent = _create_agent(client, client.headers, "待删 agent")
    group = _create_group(client, "保留组", [])
    _share(client, agent["id"], group["id"], permission="read")

    assert client.delete(f"/api/v1/agents/{agent['id']}").status_code == 204
    with SessionLocal() as db:
        assert db.query(ResourceGrant).filter(ResourceGrant.resource_id == agent["id"]).count() == 0


def test_groups_are_tenant_scoped(client, tenant_key):
    other = tenant_key("tenant-groups")
    created = client.post("/api/v1/user-groups", json={"name": "另一个租户的组"}, headers=_h(other))
    assert created.status_code == 201, created.text

    mine = client.get("/api/v1/user-groups")
    assert mine.status_code == 200
    assert mine.json() == []

    # 跨租户按 id 直接读也必须是 404，而不是「能读到但没权限」。
    missing = client.get(f"/api/v1/user-groups/{created.json()['id']}")
    assert missing.status_code == 404

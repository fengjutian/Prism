"""技能删除与引用查询：语义、边界、租户隔离。

技能名在 Agent 上是**字符串引用**（`skill_names` 存 JSON 数组）而不是外键，
所以「删技能」这件事天然带一个歧义：引用还挂着的时候怎么办？

这里选的语义是**拒绝删除**（409），而不是替用户把引用摘掉。
理由见 docs/features/tools/skills-ui.md §2.2。
"""


def _skill(client, name="polite", instructions="回答时先打招呼。"):
    response = client.post(
        "/api/v1/skills",
        json={"name": name, "description": "测试技能", "instructions": instructions},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _agent_with_skill(client, name="polite", agent_name="用技能的 Agent"):
    """建技能并建一个引用它的 Agent，返回 (agent, skill)。"""
    skill = _skill(client, name=name)
    response = client.post(
        "/api/v1/agents",
        json={"name": agent_name, "skill_names": [name]},
    )
    assert response.status_code == 201, response.text
    return response.json(), skill


# ---------------------------------------------------------------------------
# 删除
# ---------------------------------------------------------------------------


def test_delete_unreferenced_skill_returns_204(client):
    created = _skill(client)

    response = client.delete(f"/api/v1/skills/{created['id']}")
    assert response.status_code == 204, response.text
    assert client.get(f"/api/v1/skills/{created['id']}").status_code == 404


def test_delete_referenced_skill_conflicts(client):
    agent, _ = _agent_with_skill(client)
    skill_id = _skill(client, name="other")["id"]

    # 给 Agent 也挂上 other，才能制造引用
    patched = client.patch(
        f"/api/v1/agents/{agent['id']}", json={"skill_names": ["polite", "other"]}
    )
    assert patched.status_code == 200, patched.text

    response = client.delete(f"/api/v1/skills/{skill_id}")
    assert response.status_code == 409, response.text

    details = response.json()["error"]["details"]
    assert details["skill"] == "other"
    assert [item["name"] for item in details["referenced_by"]] == ["用技能的 Agent"]
    # 技能还在
    assert client.get(f"/api/v1/skills/{skill_id}").status_code == 200


def test_delete_conflict_does_not_silently_unreference(client):
    """409 不能顺手把 Agent 的引用摘掉。

    悄悄改别人的 Agent 配置（还不留版本）比「删不掉」糟糕得多。
    """
    agent, _ = _agent_with_skill(client)
    skill_id = _skill(client, name="other")["id"]
    client.patch(f"/api/v1/agents/{agent['id']}", json={"skill_names": ["polite", "other"]})

    assert client.delete(f"/api/v1/skills/{skill_id}").status_code == 409

    current = client.get(f"/api/v1/agents/{agent['id']}").json()
    assert current["skill_names"] == ["polite", "other"]


def test_delete_succeeds_after_the_reference_is_removed(client):
    agent, _ = _agent_with_skill(client)
    skill_id = _skill(client, name="other")["id"]
    client.patch(f"/api/v1/agents/{agent['id']}", json={"skill_names": ["polite", "other"]})
    assert client.delete(f"/api/v1/skills/{skill_id}").status_code == 409

    # 先摘引用
    assert (
        client.patch(f"/api/v1/agents/{agent['id']}", json={"skill_names": ["polite"]}).status_code
        == 200
    )
    # 再删就通了
    assert client.delete(f"/api/v1/skills/{skill_id}").status_code == 204


def test_delete_missing_skill_returns_404(client):
    assert client.delete("/api/v1/skills/nope").status_code == 404


def test_delete_skill_is_audited(client):
    created = _skill(client, name="audit_me")

    assert client.delete(f"/api/v1/skills/{created['id']}").status_code == 204

    logs = client.get("/api/v1/audit-logs", params={"action": "skill.delete"}).json()
    assert logs["total"] == 1
    assert logs["items"][0]["resource"] == "skill:audit_me"
    # 必须断言**动作名本身**：审计查询是前缀匹配，
    # 只看 total 会把 "skill.deleted" 也算进来，等于没测名字。
    assert logs["items"][0]["action"] == "skill.delete"


def test_delete_requires_write_skills(client, make_key):
    created = _skill(client)
    viewer = make_key("viewer")

    response = client.delete(
        f"/api/v1/skills/{created['id']}",
        headers={"Authorization": f"Bearer {viewer}"},
    )
    assert response.status_code == 403
    # 技能还在
    assert client.get(f"/api/v1/skills/{created['id']}").status_code == 200


# ---------------------------------------------------------------------------
# 引用查询
# ---------------------------------------------------------------------------


def test_references_lists_the_agents_using_the_skill(client):
    agent, skill = _agent_with_skill(client)

    response = client.get(f"/api/v1/skills/{skill['id']}/references")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["skill"] == "polite"
    assert [item["id"] for item in body["agents"]] == [agent["id"]]


def test_references_of_an_unused_skill_is_empty(client):
    created = _skill(client)

    body = client.get(f"/api/v1/skills/{created['id']}/references").json()
    assert body["agents"] == []


def test_references_of_missing_skill_returns_404(client):
    assert client.get("/api/v1/skills/nope/references").status_code == 404


def test_references_requires_read_permission(client, make_key):
    created = _skill(client)
    viewer = make_key("viewer")

    response = client.get(
        f"/api/v1/skills/{created['id']}/references",
        headers={"Authorization": f"Bearer {viewer}"},
    )
    assert response.status_code == 200  # read 就够，这是只读视图


# ---------------------------------------------------------------------------
# 租户隔离
# ---------------------------------------------------------------------------


def test_delete_skill_is_tenant_scoped(client, tenant_key):
    """别的租户的技能：404，不是 403，也不是 500。

    404 而不是 403，是为了不泄露「这个 id 在别的租户确实存在」。
    """
    other = tenant_key("tenant-b")
    response = client.post(
        "/api/v1/skills",
        json={"name": "b_skill", "instructions": "B 租户的技能"},
        headers={"Authorization": f"Bearer {other}"},
    )
    assert response.status_code == 201, response.text
    skill_id = response.json()["id"]

    # 默认租户去删 B 的技能
    assert client.delete(f"/api/v1/skills/{skill_id}").status_code == 404
    # B 的技能还在
    assert (
        client.get(
            f"/api/v1/skills/{skill_id}", headers={"Authorization": f"Bearer {other}"}
        ).status_code
        == 200
    )


def test_references_ignores_agents_from_other_tenants(client, tenant_key):
    """同名技能在两个租户各有一份，引用清单不能串。

    技能名只在租户内唯一，所以两个租户可以各有一个「polite」。
    A 租户查自己的 polite，不应该看到 B 租户引用 B 那个 polite 的 Agent。
    """
    other = tenant_key("tenant-b")
    a_skill = _skill(client, name="polite")
    response = client.post(
        "/api/v1/skills",
        json={"name": "polite", "instructions": "B 租户的礼貌"},
        headers={"Authorization": f"Bearer {other}"},
    )
    assert response.status_code == 201, response.text
    b_skill_id = response.json()["id"]

    # B 租户建一个引用它的 Agent
    b_agent = client.post(
        "/api/v1/agents",
        json={"name": "B 的 Agent", "skill_names": ["polite"]},
        headers={"Authorization": f"Bearer {other}"},
    )
    assert b_agent.status_code == 201, b_agent.text

    # A 租户查自己的 polite：没有任何引用
    body = client.get(f"/api/v1/skills/{a_skill['id']}/references").json()
    assert body["agents"] == []

    # B 租户查自己的 polite：有一个引用
    b_body = client.get(
        f"/api/v1/skills/{b_skill_id}/references",
        headers={"Authorization": f"Bearer {other}"},
    ).json()
    assert [item["name"] for item in b_body["agents"]] == ["B 的 Agent"]

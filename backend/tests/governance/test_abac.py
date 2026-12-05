"""资源级授权（ABAC）的接口与判定语义。"""

from __future__ import annotations


def _dev_headers(raw: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {raw}"}


def _create_agent(client, headers: dict[str, str], name: str) -> dict:
    response = client.post("/api/v1/agents", json={"name": name}, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


def _create_rule(client, **overrides) -> dict:
    payload = {
        "name": "owner-only-read",
        "effect": "allow",
        "resource_type": "agent",
        "action": "read",
        "subject_roles": ["developer"],
        "match": {"owner_id": "$subject.user_id"},
    }
    payload.update(overrides)
    response = client.post("/api/v1/abac/rules", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def test_rules_require_write_policy(client, make_key):
    developer = make_key("developer")
    response = client.post(
        "/api/v1/abac/rules",
        json={"name": "x", "resource_type": "agent"},
        headers=_dev_headers(developer),
    )
    assert response.status_code == 403


def test_without_rules_rbac_unchanged(client, make_key):
    """没有规则时，同租户的 developer 能看到别人建的 Agent（行为不变）。"""
    dev1 = make_key("developer")
    dev2 = make_key("developer")
    agent = _create_agent(client, _dev_headers(dev1), "owner-agent")

    response = client.get(f"/api/v1/agents/{agent['id']}", headers=_dev_headers(dev2))
    assert response.status_code == 200
    assert agent["owner_id"] is not None


def test_owner_only_rule_denies_other_developer(client, make_key):
    dev1 = make_key("developer")
    dev2 = make_key("developer")
    agent = _create_agent(client, _dev_headers(dev1), "owner-agent")
    _create_rule(client)

    # 归属人自己可以读
    assert client.get(f"/api/v1/agents/{agent['id']}", headers=_dev_headers(dev1)).status_code == 200
    # 另一个 developer 被默认拒绝
    denied = client.get(f"/api/v1/agents/{agent['id']}", headers=_dev_headers(dev2))
    assert denied.status_code == 403
    assert "ABAC" in denied.json()["error"]["message"]

    # 列表也被过滤
    listed = client.get("/api/v1/agents", headers=_dev_headers(dev2))
    assert listed.status_code == 200
    assert listed.json()["total"] == 0

    # 版本历史含完整 prompt，必须跟 Agent 本身同一道门
    assert client.get(f"/api/v1/agents/{agent['id']}/versions", headers=_dev_headers(dev2)).status_code == 403

    # 拒绝要留痕：403 不能让审计记录跟着会话回滚
    audits = client.get("/api/v1/audit-logs", params={"action": "abac.deny"})
    assert audits.status_code == 200
    assert audits.json()["total"] >= 1


def test_tool_invocation_results_follow_agent_read_rules(client, make_key, echo_tool):
    owner = _dev_headers(make_key("developer"))
    reader = _dev_headers(make_key("developer"))
    calls = []
    for headers, name in ((reader, "reader-agent"), (owner, "private-agent")):
        agent = _create_agent(client, headers, name)
        conversation = client.post(
            f"/api/v1/agents/{agent['id']}/conversations",
            json={},
            headers=headers,
        )
        assert conversation.status_code == 201, conversation.text
        policy = client.post(
            "/api/v1/policy-rules",
            json={
                "agent_id": agent["id"],
                "tool_name": "echo",
                "effect": "allow",
            },
        )
        assert policy.status_code == 201, policy.text
        invocation = client.post(
            f"/api/v1/agents/{agent['id']}/tools/echo/invoke",
            json={
                "conversation_id": conversation.json()["id"],
                "arguments": {"text": name},
            },
            headers=headers,
        )
        assert invocation.json()["status"] == "succeeded", invocation.text
        calls.append(invocation.json())
    own_call, private_call = calls
    _create_rule(client)

    listing = client.get(
        "/api/v1/tool-invocations",
        params={"limit": 1, "tool_name": "echo"},
        headers=reader,
    )
    assert listing.status_code == 200, listing.text
    page = listing.json()
    assert page["total"] == 1
    assert [item["id"] for item in page["items"]] == [own_call["invocation_id"]]
    assert page["items"][0]["result"] == {"text": "reader-agent"}
    lookup = client.get(
        "/api/v1/tool-invocations",
        params={"run_id": private_call["run_id"]},
        headers=reader,
    )
    assert lookup.status_code == 200, lookup.text
    assert lookup.json()["total"] == 0
    assert lookup.json()["items"] == []
    artifacts_url = f"/api/v1/tool-invocations/{private_call['invocation_id']}/artifacts"
    assert client.get(artifacts_url, headers=reader).status_code == 404
    assert client.get(artifacts_url, headers=owner).status_code == 200


def test_conversation_read_rule_filters_same_agent(client, agent, make_key, allow_echo):
    from app.db.session import SessionLocal
    from app.models.entities import ToolArtifact

    base = f"/api/v1/agents/{agent['id']}"
    reader = _dev_headers(make_key("developer"))
    allowed, denied = [
        client.post(f"{base}/conversations", json={"title": title}).json()["id"]
        for title in ("scoped visible", "scoped hidden")
    ]
    calls = [
        client.post(
            f"{base}/tools/echo/invoke",
            json={
                "conversation_id": ident,
                "arguments": {"text": ident},
            },
        ).json()
        for ident in (allowed, denied)
    ]
    assert all(call["status"] == "succeeded" for call in calls)
    with SessionLocal() as db:
        artifacts = [
            ToolArtifact(
                invocation_id=call["invocation_id"],
                run_id=call["run_id"],
                path=f"scoped-{index}.txt",
                tool_name="echo",
                sha256="0" * 64,
                size_bytes=1,
            )
            for index, call in enumerate(calls)
        ]
        db.add_all(artifacts)
        db.flush()
        public_artifact, private_artifact = [row.id for row in artifacts]
        db.commit()
    _create_rule(client, resource_type="conversation", match={"id": allowed})
    assert client.get(f"/api/v1/conversations/{allowed}", headers=reader).status_code == 200
    assert client.get(f"/api/v1/conversations/{denied}/messages", headers=reader).status_code == 403
    private_url = f"/api/v1/conversations/{denied}"
    for method, suffix in (
        ("get", "/versions"),
        ("get", "/versions/1"),
        ("post", "/fork"),
        ("post", "/versions"),
        ("post", "/versions/1/restore"),
    ):
        response = getattr(client, method)(
            f"{private_url}{suffix}",
            headers=reader,
            **({"json": {}} if method == "post" else {}),
        )
        assert response.status_code == 403, response.text
    for suffix in ("", "/preview", "/download"):
        response = client.get(f"/api/v1/artifacts/{private_artifact}{suffix}", headers=reader)
        assert response.status_code == 404, response.text

    for url, key, expected in (
        (f"{base}/conversations", "id", allowed),
        ("/api/v1/tool-invocations", "conversation_id", allowed),
        ("/api/v1/artifacts", "id", public_artifact),
    ):
        response = client.get(url, headers=reader, params={"limit": 1})
        assert response.status_code == 200, response.text
        assert response.json()["total"] == 1
        assert [item[key] for item in response.json()["items"]] == [expected]
    results = client.get("/api/v1/search", headers=reader, params={"q": "scoped"}).json()
    assert [hit["id"] for hit in results if hit["kind"] == "conversation"] == [allowed]
    assert [hit["id"] for hit in results if hit["kind"] == "artifact"] == [public_artifact]


def test_deny_rule_wins_over_allow(client, make_key):
    dev1 = make_key("developer")
    agent = _create_agent(client, _dev_headers(dev1), "deny-me")
    _create_rule(client)
    _create_rule(
        client,
        name="explicit-deny",
        effect="deny",
        subject_roles=["developer"],
        match={"name": "deny-me"},
        priority=1000,
    )

    response = client.get(f"/api/v1/agents/{agent['id']}", headers=_dev_headers(dev1))
    assert response.status_code == 403
    assert "explicit-deny" in response.json()["error"]["message"]


def test_abac_does_not_leak_across_tenants(client, tenant_key):
    """ABAC 规则是租户内的：另一个租户看不到、也不受它影响。"""
    other = tenant_key("tenant-abac")
    headers = _dev_headers(other)
    agent = _create_agent(client, headers, "other-tenant-agent")

    # 默认租户建一条「只允许 owner」的规则
    _create_rule(client)

    # 另一个租户没有规则，行为仍是 RBAC 直通
    response = client.get(f"/api/v1/agents/{agent['id']}", headers=headers)
    assert response.status_code == 200


def test_check_endpoint_reports_decision(client, make_key):
    dev = make_key("developer")
    agent = _create_agent(client, _dev_headers(dev), "check-me")
    _create_rule(client)

    allowed = client.post(
        "/api/v1/abac/check",
        json={"action": "read", "resource_type": "agent", "resource_id": agent["id"]},
        headers=_dev_headers(dev),
    )
    assert allowed.status_code == 200
    assert allowed.json()["allowed"] is True
    assert allowed.json()["enforced"] is True

    # 规则只覆盖 read：write 没有规则，沿用 RBAC
    fallback = client.post(
        "/api/v1/abac/check",
        json={"action": "write", "resource_type": "agent", "resource_id": agent["id"]},
        headers=_dev_headers(dev),
    )
    assert fallback.status_code == 200
    assert fallback.json()["allowed"] is True
    assert fallback.json()["enforced"] is False


def test_admin_bypass_allows_recovery(client, make_key):
    """admin 默认不被 ABAC 挡住，避免把自己锁在外面。"""
    dev = make_key("developer")
    agent = _create_agent(client, _dev_headers(dev), "admin-recover")
    _create_rule(
        client,
        name="deny-everyone",
        effect="deny",
        subject_roles=["developer", "viewer", "admin"],
        match={},
    )

    # 全局 client 用的是 admin 凭据
    assert client.get(f"/api/v1/agents/{agent['id']}").status_code == 200
    # developer 被挡
    assert client.get(f"/api/v1/agents/{agent['id']}", headers=_dev_headers(dev)).status_code == 403


def test_knowledge_base_owner_isolation(client, make_key):
    dev1 = make_key("developer")
    dev2 = make_key("developer")
    created = client.post(
        "/api/v1/knowledge-bases",
        json={"name": "private-kb"},
        headers=_dev_headers(dev1),
    )
    assert created.status_code == 201, created.text
    base = created.json()
    _create_rule(
        client,
        name="kb-owner-only",
        resource_type="knowledge_base",
        action="read",
        subject_roles=["developer"],
        match={"owner_id": "$subject.user_id"},
    )

    assert client.get(f"/api/v1/knowledge-bases/{base['id']}", headers=_dev_headers(dev1)).status_code == 200
    assert client.get(f"/api/v1/knowledge-bases/{base['id']}", headers=_dev_headers(dev2)).status_code == 403


def test_rule_update_and_delete(client):
    rule = _create_rule(client, name="temp-rule")
    updated = client.patch(
        f"/api/v1/abac/rules/{rule['id']}",
        json={"priority": 7, "enabled": False},
    )
    assert updated.status_code == 200
    assert updated.json()["priority"] == 7
    assert updated.json()["enabled"] is False

    deleted = client.delete(f"/api/v1/abac/rules/{rule['id']}")
    assert deleted.status_code == 204
    listed = client.get("/api/v1/abac/rules")
    assert all(item["id"] != rule["id"] for item in listed.json())

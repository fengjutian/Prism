"""跨租户 impersonation：授权、令牌、只读边界、撤销、审计。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.core.tenancy import DEFAULT_TENANT
from app.db.session import SessionLocal
from app.models.entities import ImpersonationGrant, Membership
from app.services.identity.api_keys import ApiKeyService

H = lambda raw: {"Authorization": f"Bearer {raw}"}  # noqa: E731


def _platform_key() -> str:
    with SessionLocal() as db:
        key, raw = ApiKeyService(db).create(name="platform-admin", role="admin", tenant_id=DEFAULT_TENANT)
        key.is_platform_admin = True
        db.commit()
    return raw


def _grant(client, platform: str, tenant: str = "tenant-b", **overrides):
    payload = {
        "tenant_id": tenant,
        "reason": "排查租户问题",
        "mode": "read_only",
        "ttl_minutes": 30,
        **overrides,
    }
    return client.post("/api/v1/impersonation/grants", json=payload, headers=H(platform))


def test_create_grant_without_user_agent_does_not_crash(client, tenant_key):
    """没有 User-Agent 也要能建授权。

    服务层曾经写的是 `(user_agent or None)[:300]`：没带 UA 的请求（脚本、
    反向代理剥头、隐私模式）会走到 `None[:300]`，直接 TypeError → 500。
    测试客户端默认会发 `testclient` 这个 UA，所以这个分支一直没人踩到。
    """
    tenant_key("tenant-b")
    platform = _platform_key()
    headers = {**H(platform), "user-agent": ""}
    response = client.post(
        "/api/v1/impersonation/grants",
        json={"tenant_id": "tenant-b", "reason": "排查租户问题", "mode": "read_only", "ttl_minutes": 30},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    assert response.json()["token"].startswith("imp_")


def test_create_grant_returns_a_one_time_token(client, tenant_key):
    tenant_key("tenant-b")
    platform = _platform_key()
    response = _grant(client, platform)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["token"].startswith("imp_")
    assert body["tenant_id"] == "tenant-b"
    assert body["mode"] == "read_only"
    assert body["target_user"] is None

    listing = client.get("/api/v1/impersonation/grants", headers=H(platform)).json()
    assert len(listing) == 1
    # 列表永远不回传令牌
    assert "token" not in listing[0]


def test_downgraded_platform_admin_cannot_impersonate(client, tenant_key):
    """平台超管标记 + 租户角色 viewer 不满足「flag 与 role 都要」的约定。"""
    tenant_key("tenant-b")
    with SessionLocal() as db:
        key, raw = ApiKeyService(db).create(name="demoted-admin", role="admin", tenant_id=DEFAULT_TENANT)
        key.is_platform_admin = True
        db.add(Membership(subject=key.id, role="viewer", tenant_id=DEFAULT_TENANT))
        db.commit()

    # 成员关系把角色降到 viewer，但 platform_admin 标记仍保留
    assert client.get("/api/v1/me", headers=H(raw)).json()["role"] == "viewer"
    assert _grant(client, raw).status_code == 403
    assert client.get("/api/v1/impersonation/grants", headers=H(raw)).status_code == 403


def test_read_only_token_reads_the_target_tenant_and_blocks_writes(client, tenant_key):
    other = tenant_key("tenant-b")
    client.post("/api/v1/agents", json={"name": "B 的 Agent"}, headers=H(other))
    platform = _platform_key()
    token = _grant(client, platform).json()["token"]

    me = client.get("/api/v1/me", headers=H(token))
    assert me.status_code == 200, me.text
    assert me.json()["impersonator"]
    assert me.json()["auth_method"] == "impersonation"
    assert me.json()["role"] == "admin"

    agents = client.get("/api/v1/agents", headers=H(token)).json()
    names = [item["name"] for item in agents["items"]]
    assert "B 的 Agent" in names

    read_audit = client.get(
        "/api/v1/audit-logs",
        params={"action": "impersonation.read"},
        headers=H(other),
    ).json()
    assert any(
        row["decision"] == "allow" and row["detail"]["path"] == "/api/v1/agents"
        for row in read_audit["items"]
    )

    denied = client.post("/api/v1/agents", json={"name": "不该建出来"}, headers=H(token))
    assert denied.status_code == 403
    assert "只读" in denied.json()["error"]["message"]

    audit = client.get(
        "/api/v1/audit-logs",
        params={"action": "impersonation.write"},
        headers=H(other),
    ).json()
    assert audit["total"] >= 1
    assert audit["items"][0]["decision"] == "deny"


def test_read_write_token_allows_writes(client, tenant_key):
    other = tenant_key("tenant-b")
    platform = _platform_key()
    token = _grant(client, platform, mode="read_write").json()["token"]

    created = client.post("/api/v1/agents", json={"name": "代操作建的"}, headers=H(token))
    assert created.status_code == 201, created.text
    assert client.get("/api/v1/agents", headers=H(other)).json()["total"] >= 1


def test_revoked_grant_invalidates_the_token(client, tenant_key):
    tenant_key("tenant-b")
    platform = _platform_key()
    created = _grant(client, platform).json()
    token = created["token"]

    response = client.post(
        f"/api/v1/impersonation/grants/{created['id']}/revoke",
        headers=H(platform),
    )
    assert response.status_code == 200
    assert client.get("/api/v1/me", headers=H(token)).status_code == 401


def test_expired_grant_is_rejected(client, tenant_key):
    tenant_key("tenant-b")
    platform = _platform_key()
    created = _grant(client, platform, ttl_minutes=1).json()
    with SessionLocal() as db:
        grant = (
            db.query(ImpersonationGrant)
            .filter_by(id=created["id"])
            .execution_options(include_all_tenants=True)
            .one()
        )
        grant.expires_at = datetime.now(UTC) - timedelta(minutes=1)
        db.commit()

    response = client.get("/api/v1/me", headers=H(created["token"]))
    assert response.status_code == 401
    assert "过期" in response.json()["error"]["message"]


def test_only_platform_admin_can_create_grants(client, make_key, tenant_key):
    tenant_key("tenant-b")
    tenant_admin = make_key("admin")
    response = _grant(client, tenant_admin)
    assert response.status_code == 403


def test_end_session_invalidates_the_token(client, tenant_key):
    tenant_key("tenant-b")
    platform = _platform_key()
    token = _grant(client, platform).json()["token"]

    current = client.get("/api/v1/impersonation/current", headers=H(token)).json()
    assert current["active"] is True
    assert current["tenant_id"] == "tenant-b"

    ended = client.post("/api/v1/impersonation/end", headers=H(token))
    assert ended.status_code == 200
    assert client.get("/api/v1/me", headers=H(token)).status_code == 401


def test_grant_actions_are_audited(client, tenant_key):
    other = tenant_key("tenant-b")
    platform = _platform_key()
    created = _grant(client, platform).json()
    client.post(f"/api/v1/impersonation/grants/{created['id']}/revoke", headers=H(platform))

    logs = client.get(
        "/api/v1/audit-logs",
        params={"action": "impersonation.grant"},
        headers=H(other),
    ).json()
    actions = [item["action"] for item in logs["items"]]
    assert "impersonation.grant.created" in actions
    assert "impersonation.grant.revoked" in actions
    assert created["token"] not in str(logs)

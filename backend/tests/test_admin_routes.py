"""管理员后台：平台超管的跨租户控制台。

这里守的是一条**权限边界**：

- 普通租户管理员（哪怕有全部权限点）**看不到**别的租户——`require_platform_admin`
  要求凭据带 `is_platform_admin` 标记，而这个标记仓库里没有任何 API 能授予；
- 反过来，平台超管**必须**能看到别的租户——`Membership` / `ApiKey` 都是 TenantScoped，
  漏掉 `include_all_tenants` 就会静默地只看到自己租户的数据。
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy import select

from app.api.v1.operations.admin_routes import router as admin_router
from app.core.security import hash_api_key
from app.db.session import SessionLocal
from app.main import app
from app.models.entities import ApiKey, Membership, Tenant
from app.services.identity.api_keys import ApiKeyService
from app.services.identity.tenants import ensure_tenant_exists


@pytest.fixture(scope="session", autouse=True)
def _register_admin_routes(client):
    """把管理员后台路由挂到 app 上（幂等兜底，见 test_preferences.py）。"""
    if not any(
        getattr(route, "path", None) == "/api/v1/admin/overview" for route in app.routes
    ):
        app.include_router(admin_router)


@pytest.fixture
def platform_admin_key(admin_auth):
    """造一把**平台超管**密钥，返回 (明文, 密钥 id)。

    `ApiKeyService.create` 不给 `platform_admin` 这个开关——它只能由引导流程或运维
    直接改库授予，所以这里直接改库里的标记。

    显式依赖 `admin_auth`：那个 fixture 会设置请求头 Authorization，
    必须在它**之后**再换成超管密钥，否则头会被盖回普通 admin。
    """

    def _factory(tenant_id: str | None = None) -> tuple[str, str]:
        with SessionLocal() as db:
            if tenant_id is not None:
                ensure_tenant_exists(db, tenant_id, name=tenant_id)
            record, raw = ApiKeyService(db).create(
                name=f"platform-{uuid4().hex[:8]}",
                role="admin",
                tenant_id=tenant_id,
            )
            record.is_platform_admin = True
            db.commit()
            return raw, record.id

    return _factory


def _add_member(subject: str, tenant_id: str, role: str = "viewer") -> None:
    with SessionLocal() as db:
        db.add(Membership(subject=subject, role=role, tenant_id=tenant_id))
        db.commit()


# ---------------------------------------------------------------------------
# 权限：不是平台超管一律 403
# ---------------------------------------------------------------------------


def test_tenant_admin_is_forbidden(client, make_key):
    client.headers["Authorization"] = f"Bearer {make_key('admin')}"
    response = client.get("/api/v1/admin/overview")
    assert response.status_code == 403, response.text


def test_admin_with_membership_is_still_forbidden(client, make_key):
    """有 membership 不等于平台超管。"""
    raw = make_key("admin")
    with SessionLocal() as db:
        record = db.scalar(select(ApiKey).where(ApiKey.key_hash == hash_api_key(raw)))
        assert record is not None
        db.add(Membership(subject=record.id, role="admin", tenant_id="default"))
        db.commit()

    client.headers["Authorization"] = f"Bearer {raw}"
    response = client.get("/api/v1/admin/overview")
    assert response.status_code == 403, response.text


def test_developer_is_forbidden(client, make_key):
    client.headers["Authorization"] = f"Bearer {make_key('developer')}"
    assert client.get("/api/v1/admin/tenants").status_code == 403


def test_missing_credentials_returns_401(client):
    client.headers.pop("Authorization", None)
    assert client.get("/api/v1/admin/overview").status_code == 401


# ---------------------------------------------------------------------------
# 跨租户可见
# ---------------------------------------------------------------------------


def test_overview_counts_are_cross_tenant(client, platform_admin_key, tenant_key):
    tenant_key("tenant-a", "admin")
    tenant_key("tenant-b", "admin")
    _add_member("oidc:alice", "tenant-a")
    _add_member("oidc:bob", "tenant-b")

    raw, _ = platform_admin_key()
    client.headers["Authorization"] = f"Bearer {raw}"

    response = client.get("/api/v1/admin/overview")
    assert response.status_code == 200, response.text
    body = response.json()
    # default + tenant-a + tenant-b
    assert body["tenants"] == 3
    assert body["active_tenants"] == 3
    # admin_auth 的密钥 + 超管密钥 + 两个租户各一把
    assert body["api_keys"] == 4
    assert body["memberships"] == 2


def test_tenant_list_is_cross_tenant_with_counts(client, platform_admin_key, tenant_key):
    tenant_key("tenant-a", "admin")
    tenant_key("tenant-b", "admin")
    _add_member("oidc:alice", "tenant-a")
    _add_member("oidc:bob", "tenant-b")

    raw, _ = platform_admin_key()
    client.headers["Authorization"] = f"Bearer {raw}"

    response = client.get("/api/v1/admin/tenants")
    assert response.status_code == 200, response.text
    tenants = {item["id"]: item for item in response.json()}
    assert {"default", "tenant-a", "tenant-b"} <= set(tenants)
    assert tenants["tenant-a"]["member_count"] == 1
    assert tenants["tenant-a"]["api_key_count"] == 1
    assert tenants["tenant-b"]["member_count"] == 1
    assert tenants["tenant-b"]["api_key_count"] == 1


def test_members_listing_is_cross_tenant(client, platform_admin_key, tenant_key):
    tenant_key("tenant-a", "admin")
    _add_member("oidc:alice", "tenant-a", role="developer")

    raw, _ = platform_admin_key()
    client.headers["Authorization"] = f"Bearer {raw}"

    response = client.get("/api/v1/admin/tenants/tenant-a/members")
    assert response.status_code == 200, response.text
    members = response.json()
    assert [(item["subject"], item["role"]) for item in members] == [("oidc:alice", "developer")]
    assert members[0]["tenant_id"] == "tenant-a"


def test_api_keys_listing_is_cross_tenant_and_summary_only(
    client, platform_admin_key, tenant_key
):
    tenant_key("tenant-a", "admin")

    raw, _ = platform_admin_key()
    client.headers["Authorization"] = f"Bearer {raw}"

    response = client.get("/api/v1/admin/tenants/tenant-a/api-keys")
    assert response.status_code == 200, response.text
    keys = response.json()
    assert len(keys) == 1
    assert keys[0]["tenant_id"] == "tenant-a"
    assert keys[0]["key_prefix"]
    # 库里只有 SHA-256 摘要，接口也不该把它带出来。
    assert "key_hash" not in keys[0]
    assert "key" not in keys[0]


def test_unknown_tenant_returns_404(client, platform_admin_key):
    raw, _ = platform_admin_key()
    client.headers["Authorization"] = f"Bearer {raw}"
    assert client.get("/api/v1/admin/tenants/nope/members").status_code == 404


# ---------------------------------------------------------------------------
# membership 不会抹掉超管标记
# ---------------------------------------------------------------------------


def test_membership_does_not_strip_platform_admin_flag(client, platform_admin_key):
    """有 membership 的超管仍然能进管理员后台。

    `resolve_membership` 只覆盖**角色**，必须把 platform_admin 标记原样带过去——
    丢了管理员后台就进不去（见 app/services/identity/tenants.py）。
    """
    raw, key_id = platform_admin_key()
    _add_member(key_id, "default", role="admin")

    client.headers["Authorization"] = f"Bearer {raw}"
    response = client.get("/api/v1/admin/overview")
    assert response.status_code == 200, response.text


def test_membership_overrides_role_but_not_platform_flag(client, platform_admin_key):
    """membership 把角色降成 viewer 时，角色那道门照样不放行。

    标记还在（不是被 membership 抹掉的），挡住请求的是**角色**。
    """
    raw, key_id = platform_admin_key()
    _add_member(key_id, "default", role="viewer")

    client.headers["Authorization"] = f"Bearer {raw}"
    response = client.get("/api/v1/admin/overview")
    assert response.status_code == 403, response.text


# ---------------------------------------------------------------------------
# 停用租户
# ---------------------------------------------------------------------------


def test_disable_tenant_takes_effect(client, platform_admin_key, tenant_key):
    tenant_admin = tenant_key("tenant-x", "admin")
    raw, _ = platform_admin_key()
    client.headers["Authorization"] = f"Bearer {raw}"

    response = client.patch("/api/v1/admin/tenants/tenant-x", json={"status": "disabled"})
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "disabled"

    # 停用后该租户的任何请求都被拒。
    client.headers["Authorization"] = f"Bearer {tenant_admin}"
    denied = client.get("/api/v1/agents")
    assert denied.status_code == 403, denied.text

    # 重新启用即可恢复。
    client.headers["Authorization"] = f"Bearer {raw}"
    again = client.patch("/api/v1/admin/tenants/tenant-x", json={"status": "active"})
    assert again.status_code == 200, again.text
    assert again.json()["status"] == "active"
    client.headers["Authorization"] = f"Bearer {tenant_admin}"
    assert client.get("/api/v1/agents").status_code == 200


def test_cannot_disable_own_tenant(client, platform_admin_key):
    """不能停用超管自己所在的租户——那会把所有人锁在外面。"""
    raw, _ = platform_admin_key()
    client.headers["Authorization"] = f"Bearer {raw}"

    response = client.patch("/api/v1/admin/tenants/default", json={"status": "disabled"})
    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "conflict"

    with SessionLocal() as db:
        assert db.get(Tenant, "default").status == "active"


def test_disable_other_tenant_is_allowed_for_a_tenant_scoped_super_admin(
    client, platform_admin_key, tenant_key
):
    """超管在别的租户时，停用自己所在租户之外的租户没问题。"""
    tenant_key("tenant-x", "admin")
    tenant_key("tenant-y", "admin")
    raw, _ = platform_admin_key(tenant_id="tenant-y")
    client.headers["Authorization"] = f"Bearer {raw}"

    response = client.patch("/api/v1/admin/tenants/tenant-x", json={"status": "disabled"})
    assert response.status_code == 200, response.text


def test_invalid_status_is_rejected(client, platform_admin_key):
    raw, _ = platform_admin_key()
    client.headers["Authorization"] = f"Bearer {raw}"
    response = client.patch("/api/v1/admin/tenants/default", json={"status": "paused"})
    assert response.status_code == 422, response.text


# ---------------------------------------------------------------------------
# 审计
# ---------------------------------------------------------------------------


def test_disabling_tenant_writes_audit_log(client, platform_admin_key, tenant_key):
    tenant_key("tenant-y", "admin")
    raw, _ = platform_admin_key()
    client.headers["Authorization"] = f"Bearer {raw}"

    assert (
        client.patch("/api/v1/admin/tenants/tenant-y", json={"status": "disabled"}).status_code
        == 200
    )

    logs = client.get("/api/v1/admin/audit-logs").json()
    entries = [item for item in logs["items"] if item["action"] == "admin.tenant.status_changed"]
    assert len(entries) == 1
    assert entries[0]["resource"] == "tenant:tenant-y"
    assert entries[0]["detail"] == {"tenant_id": "tenant-y", "from": "active", "to": "disabled"}
    assert entries[0]["actor"].startswith("key:")


def test_audit_logs_are_cross_tenant_and_paginated(client, platform_admin_key, tenant_key):
    tenant_key("tenant-a", "admin")
    tenant_key("tenant-b", "admin")
    _add_member("oidc:alice", "tenant-a")

    raw, _ = platform_admin_key()
    client.headers["Authorization"] = f"Bearer {raw}"

    # 停用租户会写一条审计——审计落在操作者所在租户，但读的时候是跨租户的。
    assert (
        client.patch("/api/v1/admin/tenants/tenant-a", json={"status": "disabled"}).status_code
        == 200
    )

    first = client.get("/api/v1/admin/audit-logs?limit=1&offset=0").json()
    assert first["limit"] == 1
    assert first["offset"] == 0
    assert len(first["items"]) == 1
    assert first["total"] >= 1
    assert first["items"][0]["action"] == "admin.tenant.status_changed"


def test_audit_log_limit_is_capped(client, platform_admin_key):
    raw, _ = platform_admin_key()
    client.headers["Authorization"] = f"Bearer {raw}"
    assert client.get("/api/v1/admin/audit-logs?limit=201").status_code == 422

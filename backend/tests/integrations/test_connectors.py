"""连接器：目录、实例、凭证与执行期解析。"""

from __future__ import annotations

import base64
import json

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.core.errors import AppError
from app.core.request_context import principal_var
from app.core.security import Principal
from app.core.tenancy import reset_tenant, set_tenant
from app.db.session import SessionLocal
from app.models.entities import ConnectorInstance
from app.services.connectors import catalog as catalog_mod
from app.services.connectors import instances as instances_mod

KEY = base64.b64encode(b"c" * 32).decode()
BASE = "/api/v1/connector-instances"


@pytest.fixture(autouse=True)
def _secrets_key(monkeypatch):
    """所有用例都要能加解密凭证；密钥本身不落库。"""
    monkeypatch.setattr(settings, "secrets_key", KEY, raising=False)
    yield


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setattr(settings, "connectors_enabled", True)
    yield


def _create(client, **body):
    payload = {"kind": "github", "name": "我的 GitHub", "credentials": {"token": "t0ken"}}
    payload.update(body)
    return client.post(BASE, json=payload)


def _principal(key_id: str = "k-1", *, role: str = "developer", user_id: str = "") -> Principal:
    return Principal(key_id=key_id, name=key_id, role=role, tenant_id="default", user_id=user_id)


# ---------------------------------------------------------------------------
# 目录
# ---------------------------------------------------------------------------


def test_catalog_has_entries_and_fields():
    entries = catalog_mod.load_catalog()
    assert len(entries) >= 10
    github = catalog_mod.get_entry("github")
    assert github is not None
    assert github.auth_kind == "personal_token"
    assert github.mcp_url.startswith("https://")
    assert github.credential_fields[0].key == "token"


def test_catalog_rejects_bad_entries(tmp_path, monkeypatch):
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"connectors": [{"kind": "BadKind", "name_zh": "x"}]}), encoding="utf-8")
    monkeypatch.setattr(settings, "connector_catalog_path", str(bad))
    catalog_mod.clear_catalog_cache()
    with pytest.raises(AppError):
        catalog_mod.load_catalog()
    catalog_mod.clear_catalog_cache()


def test_catalog_rejects_non_http_url(tmp_path, monkeypatch):
    bad = tmp_path / "bad.json"
    bad.write_text(
        json.dumps(
            {
                "connectors": [
                    {
                        "kind": "x",
                        "name_zh": "X",
                        "name_en": "X",
                        "auth_kind": "none",
                        "mcp_url": "file:///etc/passwd",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(settings, "connector_catalog_path", str(bad))
    catalog_mod.clear_catalog_cache()
    with pytest.raises(AppError):
        catalog_mod.load_catalog()
    catalog_mod.clear_catalog_cache()


def test_disabled_by_default(client):
    response = client.get("/api/v1/connectors/catalog")
    assert response.status_code == 404


# ---------------------------------------------------------------------------
# 实例
# ---------------------------------------------------------------------------


def test_catalog_endpoint_lists_entries(client, enabled):
    response = client.get("/api/v1/connectors/catalog")
    assert response.status_code == 200
    kinds = {item["kind"] for item in response.json()["connectors"]}
    assert {"github", "deepwiki"} <= kinds


def test_create_personal_instance_hides_credentials(client, enabled):
    response = _create(client)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["scope"] == "personal"
    assert body["status"] == "connected"
    assert body["server_name"].startswith("conn:")
    assert "t0ken" not in response.text
    assert body["owner_user_id"]

    with SessionLocal() as db:
        row = db.scalars(select(ConnectorInstance)).one()
        assert row.credentials_ct
        assert "t0ken" not in row.credentials_ct
        assert instances_mod.decrypt_credentials(row) == {"token": "t0ken"}


def test_duplicate_name_conflicts(client, enabled):
    assert _create(client).status_code == 201
    assert _create(client).status_code == 409


def test_oauth2_kind_is_rejected_until_p1(client, enabled):
    response = _create(client, kind="notion", name="Notion", credentials={})
    assert response.status_code == 422
    assert "OAuth" in response.json()["error"]["message"]


def test_tenant_scope_requires_admin(client, enabled, make_key):
    developer = make_key("developer")
    response = client.post(
        BASE,
        json={"kind": "github", "name": "共享", "scope": "tenant", "credentials": {"token": "x"}},
        headers={"Authorization": f"Bearer {developer}"},
    )
    assert response.status_code == 403


def test_tenant_scope_visible_to_others_and_readonly(client, enabled, make_key):
    created = _create(client, scope="tenant", name="共享 GitHub")
    assert created.status_code == 201, created.text
    instance_id = created.json()["id"]

    viewer = make_key("viewer")
    seen = client.get(BASE, headers={"Authorization": f"Bearer {viewer}"})
    assert seen.status_code == 200
    assert [item["id"] for item in seen.json()["instances"]] == [instance_id]

    # viewer 没有写权限
    patch = client.patch(
        f"{BASE}/{instance_id}",
        json={"name": "renamed"},
        headers={"Authorization": f"Bearer {viewer}"},
    )
    assert patch.status_code == 403


def test_cross_tenant_is_404(client, enabled, tenant_key):
    created = _create(client)
    instance_id = created.json()["id"]

    other = tenant_key("acme")
    listed = client.get(BASE, headers={"Authorization": f"Bearer {other}"})
    assert listed.json()["instances"] == []

    patched = client.patch(
        f"{BASE}/{instance_id}",
        json={"name": "hijack"},
        headers={"Authorization": f"Bearer {other}"},
    )
    assert patched.status_code == 404


def test_credential_rotation(client, enabled):
    created = _create(client)
    instance_id = created.json()["id"]

    patched = client.patch(
        f"{BASE}/{instance_id}", json={"credentials": {"token": "t0ken-2"}}
    )
    assert patched.status_code == 200
    with SessionLocal() as db:
        row = db.scalars(select(ConnectorInstance)).one()
        assert instances_mod.decrypt_credentials(row) == {"token": "t0ken-2"}


def test_delete_removes_instance(client, enabled):
    created = _create(client)
    instance_id = created.json()["id"]
    assert client.delete(f"{BASE}/{instance_id}").status_code == 204
    assert client.get(BASE).json()["instances"] == []


# ---------------------------------------------------------------------------
# 解析（执行期）
# ---------------------------------------------------------------------------


def test_resolve_tenant_instance_builds_spec():
    with SessionLocal() as db:
        service = instances_mod.ConnectorService(db)
        instance = service.create(
            _principal(role="admin"),
            kind="github",
            name="共享",
            scope="tenant",
            credentials={"token": "abc"},
        )
        name = instances_mod.server_name(instance.id, instance.kind)
        resolved = instances_mod.resolve_connector_server(db, name)
        assert resolved is not None
        assert resolved.spec.url == catalog_mod.get_entry("github").mcp_url
        assert resolved.spec.headers["Authorization"] == "Bearer abc"
        assert resolved.scope == "tenant"


def test_resolve_personal_requires_the_owner():
    owner = _principal("k-owner")
    with SessionLocal() as db:
        service = instances_mod.ConnectorService(db)
        instance = service.create(
            owner, kind="github", name="mine", credentials={"token": "abc"}
        )
        name = instances_mod.server_name(instance.id, instance.kind)

        with pytest.raises(AppError) as denied:
            instances_mod.resolve_connector_server(db, name)
        assert denied.value.status_code == 403

        token = principal_var.set(owner)
        try:
            assert instances_mod.resolve_connector_server(db, name) is not None
        finally:
            principal_var.reset(token)


def test_resolve_personal_falls_back_to_agent_owner(client, enabled):
    """cron / 团队运行没有当前人：按 Agent 所有者解析。"""
    from app.services.connectors.instances import ConnectorService, resolve_connector_server

    # 用「人」创建 Agent 与连接，两者 owner 都是同一个人
    with SessionLocal() as db:
        service = ConnectorService(db)
        human = _principal("k-human", user_id="user-1")
        instance = service.create(human, kind="github", name="mine2", credentials={"token": "z"})
        name = instances_mod.server_name(instance.id, instance.kind)

    agent = client.post("/api/v1/agents", json={"name": "定时任务 Agent"}).json()
    with SessionLocal() as db:
        from app.models.entities import Agent

        row = db.get(Agent, agent["id"])
        row.owner_id = "user-1"
        db.commit()

    with SessionLocal() as db:
        resolved = resolve_connector_server(db, name, agent_id=agent["id"])
        assert resolved is not None


def test_unknown_server_name_is_not_a_connector():
    with SessionLocal() as db:
        assert instances_mod.resolve_connector_server(db, "echo") is None


def test_ciphertext_is_bound_to_tenant():
    with SessionLocal() as db:
        service = instances_mod.ConnectorService(db)
        instance = service.create(
            _principal(), kind="github", name="bound", credentials={"token": "abc"}
        )
        token = set_tenant("acme")
        try:
            with pytest.raises(AppError):
                instances_mod.decrypt_credentials(instance)
        finally:
            reset_tenant(token)

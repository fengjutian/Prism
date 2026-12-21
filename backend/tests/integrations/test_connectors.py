"""连接器：目录、实例、凭证与执行期解析。"""

from __future__ import annotations

import asyncio
import base64
import json

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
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


def test_catalog_has_official_slack_oauth_connector():
    slack = catalog_mod.get_entry("slack")
    assert slack is not None
    assert slack.auth_kind == "oauth2"
    assert slack.mcp_url == "https://mcp.slack.com/mcp"
    assert slack.authorize_url == "https://slack.com/oauth/v2_user/authorize"
    assert slack.token_url == "https://slack.com/api/oauth.v2.user.access"
    assert slack.token_auth_style == "post"
    assert {"search:read.public", "channels:history", "files:read"} <= set(slack.default_scopes.split())


def test_catalog_rejects_bad_entries(tmp_path, monkeypatch):
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"connectors": [{"kind": "BadKind", "name_zh": "x"}]}), encoding="utf-8")
    monkeypatch.setattr(settings, "connector_catalog_path", str(bad))
    catalog_mod.clear_catalog_cache()
    with pytest.raises(AppError):
        catalog_mod.load_catalog()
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


def test_catalog_accepts_hosted_connector_without_remote_mcp(tmp_path, monkeypatch):
    hosted = tmp_path / "hosted.json"
    hosted.write_text(
        json.dumps(
            {
                "connectors": [
                    {
                        "kind": "example-enterprise",
                        "name_zh": "企业示例",
                        "name_en": "Enterprise Example",
                        "auth_kind": "api_key",
                        "hosted": True,
                        "header_name": "Authorization",
                        "credential_fields": [
                            {"key": "token", "label_zh": "令牌", "label_en": "Token"}
                        ],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(settings, "connector_catalog_path", str(hosted))
    catalog_mod.clear_catalog_cache()
    try:
        entry = catalog_mod.load_catalog()[0]
        assert entry.hosted is True
        assert entry.mcp_url == ""
    finally:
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
    assert {"github", "slack", "deepwiki"} <= kinds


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


def test_oauth2_instance_is_created_pending_authorization(client, enabled):
    response = _create(client, kind="notion", name="Notion", credentials={})
    assert response.status_code == 201, response.text
    assert response.json()["status"] == "needs_auth"


def test_tenant_scope_requires_admin(client, enabled, make_key):
    developer = make_key("developer")
    response = client.post(
        BASE,
        json={"kind": "github", "name": "共享", "scope": "tenant", "credentials": {"token": "x"}},
        headers={"Authorization": f"Bearer {developer}"},
    )
    assert response.status_code == 403


def test_require_writable_rejects_non_owner_with_forbidden():
    """共享实例只有创建者能改：非创建者拿到的必须是 403 的 AppError。

    直接调服务函数、不经过路由——路由层的权限依赖会先把请求挡在门外，
    把「错误码根本不存在」这种问题盖住。`ErrorCode.PERMISSION_DENIED` 曾经
    就是这么写下去的：那条路径一旦真的被执行，抛出来的会是 AttributeError。
    """
    principal = _principal("dev-1", user_id="dev-1")
    instance = ConnectorInstance(scope="tenant", created_by="someone-else", kind="github", name="shared")

    with pytest.raises(AppError) as exc:
        instances_mod.require_writable(instance, principal)
    assert exc.value.code == ErrorCode.FORBIDDEN
    assert exc.value.status_code == 403

    # 创建者本人可以改（同一个函数不该把所有租户实例都锁死）
    instance.created_by = "dev-1"
    assert instances_mod.require_writable(instance, principal) is instance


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

    patched = client.patch(f"{BASE}/{instance_id}", json={"credentials": {"token": "t0ken-2"}})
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
        resolved = asyncio.run(instances_mod.resolve_connector_server(db, name))
        assert resolved is not None
        assert resolved.spec.url == catalog_mod.get_entry("github").mcp_url
        assert resolved.spec.headers["Authorization"] == "Bearer abc"
        assert resolved.scope == "tenant"


def test_resolve_personal_requires_the_owner():
    owner = _principal("k-owner")
    with SessionLocal() as db:
        service = instances_mod.ConnectorService(db)
        instance = service.create(owner, kind="github", name="mine", credentials={"token": "abc"})
        name = instances_mod.server_name(instance.id, instance.kind)

        with pytest.raises(AppError) as denied:
            asyncio.run(instances_mod.resolve_connector_server(db, name))
        assert denied.value.status_code == 403

        token = principal_var.set(owner)
        try:
            assert asyncio.run(instances_mod.resolve_connector_server(db, name)) is not None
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
        resolved = asyncio.run(resolve_connector_server(db, name, agent_id=agent["id"]))
        assert resolved is not None


def test_unknown_server_name_is_not_a_connector():
    with SessionLocal() as db:
        assert asyncio.run(instances_mod.resolve_connector_server(db, "echo")) is None


def test_ciphertext_is_bound_to_tenant():
    with SessionLocal() as db:
        service = instances_mod.ConnectorService(db)
        instance = service.create(_principal(), kind="github", name="bound", credentials={"token": "abc"})
        token = set_tenant("acme")
        try:
            with pytest.raises(AppError):
                instances_mod.decrypt_credentials(instance)
        finally:
            reset_tenant(token)


# ---------------------------------------------------------------------------
# OAuth（P1）
# ---------------------------------------------------------------------------


NOTION_CLIENT = {"notion": {"client_id": "cid", "client_secret": "sec"}}


def _enable_notion(monkeypatch):
    from app.core.config import ConnectorOAuthClient

    monkeypatch.setattr(
        settings,
        "connector_oauth_clients",
        {"notion": ConnectorOAuthClient(client_id="cid", client_secret="sec")},
        raising=False,
    )


def _enable_slack(monkeypatch):
    from app.core.config import ConnectorOAuthClient

    monkeypatch.setattr(
        settings,
        "connector_oauth_clients",
        {"slack": ConnectorOAuthClient(client_id="slack-cid", client_secret="slack-sec")},
        raising=False,
    )


def _start_url(client, instance_id: str) -> str:
    response = client.get(
        "/api/v1/connectors/notion/oauth/start",
        params={"instance_id": instance_id},
        follow_redirects=False,
    )
    assert response.status_code == 302, response.text
    return response.headers["location"]


def test_oauth_start_redirects_to_provider(client, enabled, monkeypatch):
    _enable_notion(monkeypatch)
    created = _create(client, kind="notion", name="Notion", credentials={})
    url = _start_url(client, created.json()["id"])
    assert url.startswith("https://api.notion.com/v1/oauth/authorize")
    assert "client_id=cid" in url
    assert "code_challenge_method=S256" in url
    assert "state=" in url


def test_slack_oauth_discovers_metadata_and_resource(monkeypatch):
    import httpx

    from app.services.connectors import oauth

    _enable_slack(monkeypatch)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/.well-known/oauth-protected-resource/mcp":
            return httpx.Response(
                200,
                json={
                    "resource": "https://mcp.slack.com/mcp",
                    "authorization_servers": ["https://mcp.slack.com"],
                },
            )
        if request.url.path == "/.well-known/oauth-authorization-server":
            return httpx.Response(
                200,
                json={
                    "issuer": "https://mcp.slack.com",
                    "authorization_endpoint": "https://slack.com/oauth/v2_user/authorize",
                    "token_endpoint": "https://slack.com/api/oauth.v2.user.access",
                    "scopes_supported": ["search:read.public", "channels:history"],
                },
            )
        return httpx.Response(404)

    client = asyncio.run(oauth.resolve_client("slack", transport=httpx.MockTransport(handler)))
    assert client.authorize_url == "https://slack.com/oauth/v2_user/authorize"
    assert client.token_url == "https://slack.com/api/oauth.v2.user.access"
    assert client.resource == "https://mcp.slack.com/mcp"

    url = oauth.build_authorize_url(client, redirect_uri="https://prism.test/callback", state="s", challenge="c")
    assert httpx.URL(url).params["resource"] == "https://mcp.slack.com/mcp"


def test_slack_oauth_falls_back_to_catalog_when_metadata_is_unavailable(monkeypatch):
    import httpx

    from app.services.connectors import oauth

    _enable_slack(monkeypatch)
    transport = httpx.MockTransport(lambda request: httpx.Response(503))
    client = asyncio.run(oauth.resolve_client("slack", transport=transport))
    assert client.authorize_url == "https://slack.com/oauth/v2_user/authorize"
    assert client.token_url == "https://slack.com/api/oauth.v2.user.access"


def test_oauth_callback_stores_tokens(client, enabled, monkeypatch):
    import httpx

    from app.services.connectors import oauth

    _enable_notion(monkeypatch)
    created = _create(client, kind="notion", name="Notion", credentials={})
    url = _start_url(client, created.json()["id"])
    state = httpx.URL(url).params["state"]

    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://api.notion.com/v1/oauth/token"
        # Notion 走 HTTP Basic，凭据不进 form
        assert request.headers.get("authorization", "").startswith("Basic ")
        return httpx.Response(
            200,
            json={"access_token": "at-1", "refresh_token": "rt-1", "expires_in": 3600},
        )

    oauth.set_oauth_transport(httpx.MockTransport(handler))
    try:
        response = client.get(
            "/api/v1/connectors/oauth/callback",
            params={"code": "c1", "state": state},
            follow_redirects=False,
        )
    finally:
        oauth.set_oauth_transport(None)

    assert response.status_code == 303, response.text
    with SessionLocal() as db:
        row = db.scalars(select(ConnectorInstance)).one()
        assert row.status == "connected"
        assert instances_mod.decrypt_credentials(row)["token"] == "at-1"
        assert row.expires_at is not None


def test_oauth_callback_rejects_tampered_state(client, enabled, monkeypatch):
    _enable_notion(monkeypatch)
    _create(client, kind="notion", name="Notion", credentials={})
    response = client.get(
        "/api/v1/connectors/oauth/callback",
        params={"code": "c1", "state": "forged.signature"},
        follow_redirects=False,
    )
    assert response.status_code == 422


def test_expired_token_is_refreshed_on_use(monkeypatch):
    import asyncio
    import time

    import httpx

    from app.services.connectors import oauth

    _enable_notion(monkeypatch)
    with SessionLocal() as db:
        service = instances_mod.ConnectorService(db)
        instance = service.create(_principal(role="admin"), kind="notion", name="Notion", scope="tenant")
        instances_mod.save_tokens(
            db,
            instance,
            {"token": "old", "refresh_token": "rt-1", "expires_at": str(int(time.time()) - 10)},
        )
        name = instances_mod.server_name(instance.id, instance.kind)

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"access_token": "new-at", "expires_in": 3600})

        oauth.set_oauth_transport(httpx.MockTransport(handler))
        try:
            resolved = asyncio.run(instances_mod.resolve_connector_server(db, name))
        finally:
            oauth.set_oauth_transport(None)

        assert resolved.spec.headers["Authorization"] == "Bearer new-at"
        assert instances_mod.decrypt_credentials(instance)["token"] == "new-at"


def test_missing_refresh_token_marks_needs_auth(monkeypatch):
    import asyncio
    import time

    _enable_notion(monkeypatch)
    with SessionLocal() as db:
        service = instances_mod.ConnectorService(db)
        instance = service.create(_principal(role="admin"), kind="notion", name="Notion", scope="tenant")
        instances_mod.save_tokens(db, instance, {"token": "old", "expires_at": str(int(time.time()) - 10)})
        name = instances_mod.server_name(instance.id, instance.kind)
        with pytest.raises(AppError) as denied:
            asyncio.run(instances_mod.resolve_connector_server(db, name))
        assert denied.value.status_code == 401
        assert instance.status == "needs_auth"


# ---------------------------------------------------------------------------
# 白名单（P2）
# ---------------------------------------------------------------------------


def test_create_with_allowlists(client, enabled):
    response = _create(
        client,
        allowed_tools=["create_issue", "create_issue", " "],
        allowed_agent_ids=["agent-1"],
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["allowed_tools"] == ["create_issue"]
    assert body["allowed_agent_ids"] == ["agent-1"]


def test_update_allowlists(client, enabled):
    created = _create(client)
    instance_id = created.json()["id"]
    patched = client.patch(f"{BASE}/{instance_id}", json={"allowed_tools": ["search_code"]})
    assert patched.status_code == 200
    assert patched.json()["allowed_tools"] == ["search_code"]


def test_allowed_tools_filter_sync():
    class _Tool:
        def __init__(self, name: str) -> None:
            self.name = name
            self.description = name
            self.input_schema = {"type": "object", "properties": {}}

    with SessionLocal() as db:
        service = instances_mod.ConnectorService(db)
        instance = service.create(
            _principal(role="admin"),
            kind="github",
            name="filtered",
            scope="tenant",
            credentials={"token": "t"},
            allowed_tools=["create_issue"],
        )
        tools = [_Tool("create_issue"), _Tool("search_code")]
        assert [tool.name for tool in instances_mod.filter_tools(instance, tools)] == ["create_issue"]

        unrestricted = service.create(
            _principal(role="admin"),
            kind="github",
            name="all",
            scope="tenant",
            credentials={"token": "t"},
        )
        assert len(instances_mod.filter_tools(unrestricted, tools)) == 2


def test_agent_allowlist_denies_other_agents(client, enabled):
    import asyncio

    with SessionLocal() as db:
        service = instances_mod.ConnectorService(db)
        instance = service.create(
            _principal(role="admin"),
            kind="github",
            name="ops-only",
            scope="tenant",
            credentials={"token": "t"},
            allowed_agent_ids=["agent-ops"],
        )
        name = instances_mod.server_name(instance.id, instance.kind)

        allowed = asyncio.run(instances_mod.resolve_connector_server(db, name, agent_id="agent-ops"))
        assert allowed is not None

        with pytest.raises(AppError) as denied:
            asyncio.run(instances_mod.resolve_connector_server(db, name, agent_id="agent-other"))
        assert denied.value.status_code == 403

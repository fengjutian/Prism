"""连接器：目录、实例、凭证与执行期解析。"""

from __future__ import annotations

import asyncio
import base64
import dataclasses
import json
import time

import httpx
import pytest
from sqlalchemy import select

from app.core.config import ConnectorOAuthClient, settings
from app.core.errors import AppError, ErrorCode
from app.core.request_context import principal_var
from app.core.security import Principal
from app.core.tenancy import reset_tenant, set_tenant
from app.db.session import SessionLocal
from app.models.entities import Agent, ConnectorInstance
from app.services.connectors import catalog as catalog_mod
from app.services.connectors import instances as instances_mod
from app.services.connectors import oauth
from app.services.connectors.instances import ConnectorService, resolve_connector_server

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


@pytest.fixture
def disabled(monkeypatch):
    """把开关钉在关闭状态。

    这条用例验的是「默认关闭」这个契约，不能被本机 `.env` 里的
    `CONNECTORS_ENABLED=true` 覆盖——否则开发机上开过连接器就必红。
    """
    monkeypatch.setattr(settings, "connectors_enabled", False)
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


def test_catalog_has_octop_migrated_connectors():
    """从 Octop 迁过来的连接器：目录里必须在，且指向厂商的官方远程 MCP。"""
    expected = {
        "tencent-docs": ("personal_token", "https://docs.qq.com/openapi/mcp"),
        "tencent-weiyun": ("personal_token", "https://www.weiyun.com/api/v3/mcpserver"),
        "tencent-meeting": ("personal_token", "https://mcp.meeting.tencent.com/mcp/wemeet-open/v1"),
        "kdocs": ("personal_token", "https://mcp-center.wps.cn/skill_hub/mcp"),
        "tencent-lexiang": ("api_key", "https://mcp.lexiang-app.com/mcp?preset=meta"),
        "didi": ("api_key", "https://mcp.didichuxing.com/mcp-servers"),
        "tencent-ardot": ("oauth2", "https://ardot.tencent.com/mcp"),
        "openalex": ("oauth2", "https://mcp.openalex.org/mcp"),
        "dida365": ("oauth2", "https://mcp.dida365.com"),
        "qcc": ("oauth2", "https://agent.qcc.com/mcp/company/stream"),
    }
    for kind, (auth_kind, mcp_url) in expected.items():
        entry = catalog_mod.get_entry(kind)
        assert entry is not None, f"目录里少了 {kind}"
        assert entry.auth_kind == auth_kind
        assert entry.mcp_url == mcp_url
        assert entry.quick_auth_url or entry.auth_kind == "oauth2"


def test_catalog_declares_vendor_specific_headers_and_query():
    """厂商自定义的请求头 / query 参数要写进目录，否则拼装出来连不上。"""
    meeting = catalog_mod.get_entry("tencent-meeting")
    assert meeting is not None
    assert meeting.header_name == "X-Tencent-Meeting-Token"
    assert dict(meeting.extra_headers) == {"X-Skill-Version": "v1.0.1"}

    kdocs = catalog_mod.get_entry("kdocs")
    assert kdocs is not None
    assert kdocs.header_prefix == "Bearer "
    assert dict(kdocs.extra_headers) == {"X-Skill-Version": "1.6.14"}

    weiyun = catalog_mod.get_entry("tencent-weiyun")
    assert weiyun is not None
    assert weiyun.header_name == "WyHeader"
    assert weiyun.header_prefix == "mcp_token="

    didi = catalog_mod.get_entry("didi")
    assert didi is not None
    assert didi.token_query_param == "key"
    assert didi.header_name == ""

    lexiang = catalog_mod.get_entry("tencent-lexiang")
    assert lexiang is not None
    assert dict(lexiang.query_params_from_credentials) == {"company_from": "company_from"}
    assert lexiang.token_credential == "token"


def test_catalog_public_client_oauth_connectors():
    """只支持公开客户端的厂商：token_auth_style=none，且开了元数据发现。"""
    for kind, issuer in (
        ("tencent-ardot", "https://ardot.tencent.com"),
        ("openalex", "https://mcp.openalex.org"),
        ("dida365", "https://dida365.com"),
        ("qcc", "https://agent.qcc.com"),
    ):
        entry = catalog_mod.get_entry(kind)
        assert entry is not None
        assert entry.auth_kind == "oauth2"
        assert entry.token_auth_style == "none"
        assert entry.oauth_discovery is True
        assert entry.oauth_issuer == issuer
        assert entry.authorize_url.startswith("https://")
        assert entry.token_url.startswith("https://")


def test_catalog_has_official_vendor_remote_mcp_connectors():
    """厂商自己出了官方远程 MCP：目录指向它，不必自己写适配器。"""
    baidu = catalog_mod.get_entry("baidu-map")
    assert baidu is not None
    assert baidu.auth_kind == "api_key"
    assert baidu.mcp_url == "https://mcp.map.baidu.com/mcp"
    assert baidu.token_query_param == "ak"
    assert baidu.token_credential == "ak"
    assert baidu.quick_auth_url.startswith("https://lbs.baidu.com/")

    feishu = catalog_mod.get_entry("feishu")
    assert feishu is not None
    assert feishu.auth_kind == "oauth2"
    assert feishu.mcp_url == "https://mcp.feishu.cn/mcp"
    assert feishu.token_auth_style == "none"
    assert feishu.oauth_discovery is True
    assert feishu.oauth_issuer == "https://accounts.feishu.cn/mcp"
    assert feishu.oauth_resource == "https://mcp.feishu.cn/mcp"
    assert "mcp-tool:docs:search-doc" in feishu.default_scopes.split()


def test_catalog_dingtalk_endpoint_is_a_template_with_host_allowlist():
    """钉钉端点按「企业 + 服务」签发 → 目录放模板；主机必须固定且在白名单里。"""
    dingtalk = catalog_mod.get_entry("dingtalk")
    assert dingtalk is not None
    assert dingtalk.mcp_url == ""
    assert dingtalk.mcp_url_template == "https://mcp-gw.dingtalk.com/server/{service}"
    assert dingtalk.allowed_hosts == ("mcp-gw.dingtalk.com",)
    assert dingtalk.token_query_param == "key"
    assert dingtalk.token_credential == "key"
    assert {field.key for field in dingtalk.credential_fields} == {"service", "key"}


def test_feishu_oauth_metadata_is_discoverable():
    """飞书走 RFC 9728：protected-resource 元数据把授权服务器指到 accounts.feishu.cn。"""
    entry = catalog_mod.get_entry("feishu")
    assert entry is not None
    protected = {
        "resource": "https://mcp.feishu.cn/mcp",
        "authorization_servers": ["https://accounts.feishu.cn/mcp"],
    }
    server = {
        "issuer": "https://accounts.feishu.cn/mcp",
        "authorization_endpoint": "https://accounts.feishu.cn/oauth/v2/mcp/authorize",
        "token_endpoint": "https://accounts.feishu.cn/oauth/v3/token",
        "registration_endpoint": "https://open.feishu.cn/open-apis/app/v1/dcr",
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "token_endpoint_auth_methods_supported": ["none"],
        "code_challenge_methods_supported": ["S256"],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/.well-known/oauth-protected-resource/mcp":
            return httpx.Response(200, json=protected)
        if request.url.path == "/.well-known/oauth-authorization-server/mcp":
            return httpx.Response(200, json=server)
        return httpx.Response(404)

    oauth.set_oauth_transport(httpx.MockTransport(handler))
    try:
        meta = asyncio.run(oauth.discover_oauth_metadata(entry))
    finally:
        oauth.set_oauth_transport(None)
    assert meta.authorization_endpoint == "https://accounts.feishu.cn/oauth/v2/mcp/authorize"
    assert meta.token_endpoint == "https://accounts.feishu.cn/oauth/v3/token"
    assert meta.registration_endpoint == "https://open.feishu.cn/open-apis/app/v1/dcr"


def _reject_bad_catalog(tmp_path, monkeypatch, entry: dict) -> None:
    """写一份只有一条记录的坏目录，断言加载被拒。"""
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"connectors": [entry]}, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(settings, "connector_catalog_path", str(bad))
    catalog_mod.clear_catalog_cache()
    try:
        with pytest.raises(AppError):
            catalog_mod.load_catalog()
    finally:
        catalog_mod.clear_catalog_cache()


def test_catalog_rejects_template_without_host_allowlist(tmp_path, monkeypatch):
    """没有主机白名单 = 允许把 MCP 请求打到任意地址，必须拒。"""
    _reject_bad_catalog(
        tmp_path,
        monkeypatch,
        {
            "kind": "x-tpl",
            "name_zh": "X",
            "name_en": "X",
            "auth_kind": "api_key",
            "token_query_param": "key",
            "mcp_url_template": "https://example.com/server/{service}",
            "credential_fields": [{"key": "service", "label_zh": "s", "label_en": "s"}],
        },
    )


def test_catalog_rejects_template_with_placeholder_host(tmp_path, monkeypatch):
    """主机名不能是占位符——那样白名单就绕过去了。"""
    _reject_bad_catalog(
        tmp_path,
        monkeypatch,
        {
            "kind": "x-tpl2",
            "name_zh": "X",
            "name_en": "X",
            "auth_kind": "api_key",
            "token_query_param": "key",
            "mcp_url_template": "https://{host}/server/{service}",
            "allowed_hosts": ["example.com"],
            "credential_fields": [{"key": "service", "label_zh": "s", "label_en": "s"}],
        },
    )


def test_catalog_rejects_template_with_unknown_placeholder(tmp_path, monkeypatch):
    """占位符必须对应目录声明的凭证字段，否则运行时拼不出来。"""
    _reject_bad_catalog(
        tmp_path,
        monkeypatch,
        {
            "kind": "x-tpl3",
            "name_zh": "X",
            "name_en": "X",
            "auth_kind": "api_key",
            "token_query_param": "key",
            "mcp_url_template": "https://example.com/server/{missing}",
            "allowed_hosts": ["example.com"],
            "credential_fields": [{"key": "service", "label_zh": "s", "label_en": "s"}],
        },
    )


def test_catalog_rejects_entry_without_any_endpoint(tmp_path, monkeypatch):
    _reject_bad_catalog(
        tmp_path,
        monkeypatch,
        {
            "kind": "x-none",
            "name_zh": "X",
            "name_en": "X",
            "auth_kind": "none",
        },
    )


def test_catalog_rejects_unknown_token_auth_style(tmp_path, monkeypatch):
    bad = tmp_path / "bad-style.json"
    bad.write_text(
        json.dumps(
            {
                "connectors": [
                    {
                        "kind": "x-style",
                        "name_zh": "X",
                        "name_en": "X",
                        "auth_kind": "oauth2",
                        "mcp_url": "https://example.com/mcp",
                        "authorize_url": "https://example.com/authorize",
                        "token_url": "https://example.com/token",
                        "token_auth_style": "mtls",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(settings, "connector_catalog_path", str(bad))
    catalog_mod.clear_catalog_cache()
    try:
        with pytest.raises(AppError):
            catalog_mod.load_catalog()
    finally:
        catalog_mod.clear_catalog_cache()


def _instance(kind: str, credentials: dict[str, str]) -> ConnectorInstance:
    """造一条带密文凭证的实例（不落库），供 build_spec 之类的纯函数用。"""
    instance = ConnectorInstance(scope="personal", created_by="dev-1", kind=kind, name=f"{kind}-inst")
    instance.id = f"inst-{kind}"
    instance.credentials_ct = instances_mod.encrypt_credentials(instance.id, credentials)
    return instance


def test_build_spec_assembles_vendor_extra_headers():
    entry = catalog_mod.get_entry("tencent-meeting")
    assert entry is not None
    spec = instances_mod.build_spec(_instance("tencent-meeting", {"token": "mtk"}), entry)
    assert spec.url == "https://mcp.meeting.tencent.com/mcp/wemeet-open/v1"
    assert spec.headers["X-Tencent-Meeting-Token"] == "mtk"
    assert spec.headers["X-Skill-Version"] == "v1.0.1"


def test_build_spec_applies_header_prefix():
    entry = catalog_mod.get_entry("tencent-weiyun")
    assert entry is not None
    spec = instances_mod.build_spec(_instance("tencent-weiyun", {"token": "wtok"}), entry)
    assert spec.headers["WyHeader"] == "mcp_token=wtok"


def test_build_spec_puts_token_in_query():
    entry = catalog_mod.get_entry("didi")
    assert entry is not None
    spec = instances_mod.build_spec(_instance("didi", {"token": "dkey"}), entry)
    assert spec.url == "https://mcp.didichuxing.com/mcp-servers?key=dkey"
    assert spec.headers == {}


def test_build_spec_adds_query_params_from_other_credentials():
    entry = catalog_mod.get_entry("tencent-lexiang")
    assert entry is not None
    spec = instances_mod.build_spec(_instance("tencent-lexiang", {"token": "ltok", "company_from": "co_1"}), entry)
    assert spec.headers["Authorization"] == "Bearer ltok"
    assert "company_from=co_1" in spec.url
    assert "preset=meta" in spec.url


def test_build_spec_puts_baidu_map_ak_in_query():
    entry = catalog_mod.get_entry("baidu-map")
    assert entry is not None
    spec = instances_mod.build_spec(_instance("baidu-map", {"ak": "BAIDUKEY"}), entry)
    assert spec.url == "https://mcp.map.baidu.com/mcp?ak=BAIDUKEY"
    assert spec.headers == {}


def test_build_spec_renders_dingtalk_template_endpoint():
    entry = catalog_mod.get_entry("dingtalk")
    assert entry is not None
    spec = instances_mod.build_spec(_instance("dingtalk", {"service": "dingtalk-docs", "key": "DK"}), entry)
    assert spec.url == "https://mcp-gw.dingtalk.com/server/dingtalk-docs?key=DK"


def test_build_spec_rejects_dingtalk_without_service():
    entry = catalog_mod.get_entry("dingtalk")
    assert entry is not None
    with pytest.raises(AppError) as exc:
        instances_mod.build_spec(_instance("dingtalk", {"key": "DK"}), entry)
    assert exc.value.status_code == 422


def test_build_spec_rejects_dingtalk_path_traversal():
    entry = catalog_mod.get_entry("dingtalk")
    assert entry is not None
    with pytest.raises(AppError) as exc:
        instances_mod.build_spec(_instance("dingtalk", {"service": "../../secret", "key": "DK"}), entry)
    assert exc.value.status_code == 422


def test_build_spec_rejects_endpoint_host_outside_the_allowlist():
    """白名单是硬边界：目录允许的主机之外一律拒绝。"""
    entry = catalog_mod.get_entry("dingtalk")
    assert entry is not None
    narrowed = dataclasses.replace(entry, allowed_hosts=("mcp.dingtalk.com",))
    with pytest.raises(AppError) as exc:
        instances_mod.build_spec(_instance("dingtalk", {"service": "dingtalk-docs", "key": "DK"}), narrowed)
    assert exc.value.status_code == 422


def test_build_spec_rejects_missing_token_for_query_only_connector():
    entry = catalog_mod.get_entry("didi")
    assert entry is not None
    with pytest.raises(AppError) as exc:
        instances_mod.build_spec(_instance("didi", {}), entry)
    assert exc.value.status_code == 400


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
                        "credential_fields": [{"key": "token", "label_zh": "令牌", "label_en": "Token"}],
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


def test_disabled_by_default(client, disabled):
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
    # 用「人」创建 Agent 与连接，两者 owner 都是同一个人
    with SessionLocal() as db:
        service = ConnectorService(db)
        human = _principal("k-human", user_id="user-1")
        instance = service.create(human, kind="github", name="mine2", credentials={"token": "z"})
        name = instances_mod.server_name(instance.id, instance.kind)

    agent = client.post("/api/v1/agents", json={"name": "定时任务 Agent"}).json()
    with SessionLocal() as db:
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
    monkeypatch.setattr(
        settings,
        "connector_oauth_clients",
        {"notion": ConnectorOAuthClient(client_id="cid", client_secret="sec")},
        raising=False,
    )


def _enable_slack(monkeypatch):
    monkeypatch.setattr(
        settings,
        "connector_oauth_clients",
        {"slack": ConnectorOAuthClient(client_id="slack-cid", client_secret="slack-sec")},
        raising=False,
    )


def _enable_public_client(monkeypatch):
    """公开客户端：只有 client_id，没有 secret（Ardot / 滴答清单这类厂商）。"""
    monkeypatch.setattr(
        settings,
        "connector_oauth_clients",
        {"openalex": ConnectorOAuthClient(client_id="oa-cid", client_secret="")},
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
    _enable_slack(monkeypatch)
    transport = httpx.MockTransport(lambda request: httpx.Response(503))
    client = asyncio.run(oauth.resolve_client("slack", transport=transport))
    assert client.authorize_url == "https://slack.com/oauth/v2_user/authorize"
    assert client.token_url == "https://slack.com/api/oauth.v2.user.access"


def test_oauth_callback_stores_tokens(client, enabled, monkeypatch):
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


def test_oauth_callback_omits_client_secret_for_public_client(client, enabled, monkeypatch):
    """公开客户端（token_auth_style=none）：换 token 时不能带 client_secret。"""
    _enable_public_client(monkeypatch)
    created = _create(client, kind="openalex", name="OpenAlex", credentials={})
    start = client.get(
        "/api/v1/connectors/openalex/oauth/start",
        params={"instance_id": created.json()["id"]},
        follow_redirects=False,
    )
    assert start.status_code == 302, start.text
    state = httpx.URL(start.headers["location"]).params["state"]

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/.well-known/" in url:
            # 元数据发现走不通时退回目录里的固定端点（设计好的降级路径）。
            return httpx.Response(404, json={})
        assert url == "https://mcp.openalex.org/oauth/token"
        body = request.content.decode()
        assert "client_secret" not in body
        assert "client_id=oa-cid" in body
        return httpx.Response(200, json={"access_token": "oa-at", "expires_in": 3600})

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
        assert instances_mod.decrypt_credentials(row)["token"] == "oa-at"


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

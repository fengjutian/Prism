"""bridge/service.py：地址校验、密钥落库、状态流转、对端响应投影。

这里测的是**这一层自己的边界**：入参非法时给不给明确错误、密钥有没有真的加密、
状态更新会不会把超长 error 原样塞进库里、对端返回的形状变了会不会炸。
建连/断连的 HTTP 路径已在 `test_bridge.py` 里覆盖，不重复。
"""

from __future__ import annotations

import base64
from uuid import uuid4

import pytest

from app.core.config import settings
from app.core.errors import AppError
from app.core.security import Principal
from app.core.tenancy import DEFAULT_TENANT, reset_tenant, set_tenant
from app.db.session import SessionLocal
from app.models.entities import AuditLog, BridgeConnection
from app.services.bridge import service

AAD_KEY = base64.b64encode(b"b" * 32).decode()


@pytest.fixture(autouse=True)
def _bridge_settings(monkeypatch):
    monkeypatch.setattr(settings, "bridge_enabled", True)
    monkeypatch.setattr(settings, "secrets_key", AAD_KEY)
    yield


@pytest.fixture
def db():
    with SessionLocal() as session:
        token = set_tenant(DEFAULT_TENANT)
        try:
            yield session
        finally:
            reset_tenant(token)


@pytest.fixture
def principal():
    return Principal(key_id="k-1", name="admin", role="admin", tenant_id=DEFAULT_TENANT, user_id="u-1")


def _make_connection(db, principal, *, name=None, url="https://peer.example") -> BridgeConnection:
    record, _secret = service.create_outbound(
        db, principal, name=name or f"peer-{uuid4().hex[:6]}", base_url=url, api_key="oak_peer_key"
    )
    return record


# ---------------------------------------------------------------------------
# 地址与标识
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("https://peer.example", "https://peer.example"),
        ("https://peer.example/", "https://peer.example"),
        ("https://peer.example/api/v1?x=1#frag", "https://peer.example"),
        ("  https://peer.example:8443  ", "https://peer.example:8443"),
    ],
)
def test_normalize_peer_url_strips_path_and_query(raw, expected):
    assert service.normalize_peer_url(raw) == expected


@pytest.mark.parametrize(
    ("raw", "fragment"),
    [
        ("", "不能为空"),
        ("ftp://peer.example", "http(s)"),
        ("https:///nohost", "缺少主机名"),
        ("not-a-url", "http(s)"),
    ],
)
def test_normalize_peer_url_rejects_bad_input(raw, fragment):
    with pytest.raises(AppError) as exc:
        service.normalize_peer_url(raw)
    assert exc.value.status_code == 422
    assert fragment in exc.value.message


def test_normalize_peer_url_rejects_plain_http_by_default(monkeypatch):
    monkeypatch.setattr(settings, "bridge_allow_insecure", False)
    with pytest.raises(AppError) as exc:
        service.normalize_peer_url("http://peer.local")
    assert exc.value.status_code == 422
    assert "https" in exc.value.message


def test_normalize_peer_url_allows_http_when_explicitly_permitted(monkeypatch):
    monkeypatch.setattr(settings, "bridge_allow_insecure", True)
    assert service.normalize_peer_url("http://peer.local:8080") == "http://peer.local:8080"


def test_websocket_url_switches_scheme_and_carries_token():
    assert service.websocket_url("https://peer.example", "t0k") == (
        f"wss://peer.example{service.BRIDGE_PATH}?token=t0k"
    )
    assert service.websocket_url("http://peer.local:8080", "t0k").startswith("ws://peer.local:8080")


def test_instance_id_prefers_explicit_setting_and_truncates(monkeypatch):
    monkeypatch.setattr(settings, "bridge_instance_id", "x" * 200)
    assert service.instance_id() == "x" * 120


def test_instance_id_is_stable_without_explicit_setting(monkeypatch):
    monkeypatch.setattr(settings, "bridge_instance_id", "")
    assert service.instance_id() == service.instance_id()
    assert service.instance_id().startswith("inst_")


def test_secret_aad_binds_tenant_and_connection():
    first = service.secret_aad("tenant-a", "conn-1")
    assert first != service.secret_aad("tenant-b", "conn-1")
    assert first != service.secret_aad("tenant-a", "conn-2")


# ---------------------------------------------------------------------------
# 建连 / 删连
# ---------------------------------------------------------------------------


def test_create_outbound_refuses_when_bridge_disabled(db, principal, monkeypatch):
    monkeypatch.setattr(settings, "bridge_enabled", False)
    with pytest.raises(AppError) as exc:
        service.create_outbound(db, principal, name="p", base_url="https://peer.example", api_key="k")
    assert exc.value.status_code == 403


@pytest.mark.parametrize(("api_key", "fragment"), [("", "缺少"), ("k" * 501, "过长")])
def test_create_outbound_validates_api_key(db, principal, api_key, fragment):
    with pytest.raises(AppError) as exc:
        service.create_outbound(db, principal, name="p", base_url="https://peer.example", api_key=api_key)
    assert exc.value.status_code == 422
    assert fragment in exc.value.message


def test_create_outbound_enforces_connection_limit(db, principal, monkeypatch):
    monkeypatch.setattr(settings, "bridge_max_connections", 1)
    _make_connection(db, principal)
    with pytest.raises(AppError) as exc:
        service.create_outbound(db, principal, name="second", base_url="https://peer.example", api_key="oak_x")
    assert exc.value.status_code == 409


def test_create_outbound_encrypts_secret_and_audits(db, principal):
    record = _make_connection(db, principal)

    assert record.secret_ct and "oak_peer_key" not in record.secret_ct
    assert service.peer_secret(record) == "oak_peer_key"
    assert record.status == service.STATUS_DISCONNECTED
    assert record.direction == service.DIRECTION_OUTBOUND

    actions = [row.action for row in db.query(AuditLog).filter(AuditLog.action == "bridge.connect").all()]
    assert actions, "建连必须留审计"


def test_peer_secret_refuses_record_without_ciphertext(db, principal):
    record = _make_connection(db, principal)
    record.secret_ct = ""
    with pytest.raises(AppError) as exc:
        service.peer_secret(record)
    assert exc.value.status_code == 422


def test_delete_connection_audits_only_outbound(db, principal):
    record = _make_connection(db, principal)
    service.delete_connection(db, principal, record.id)
    assert db.get(BridgeConnection, record.id) is None

    inbound = BridgeConnection(
        tenant_id=DEFAULT_TENANT,
        connection_id=service.new_connection_id(),
        name="inbound",
        peer_base_url="https://peer.example",
        direction=service.DIRECTION_INBOUND,
        status=service.STATUS_CONNECTED,
    )
    db.add(inbound)
    db.commit()
    before = db.query(AuditLog).filter(AuditLog.action == "bridge.disconnect").count()
    service.delete_connection(db, principal, inbound.id)
    after = db.query(AuditLog).filter(AuditLog.action == "bridge.disconnect").count()
    assert after == before, "入站连接的删除由对端发起，不该在本端写 disconnect 审计"


def test_get_connection_missing_is_404(db):
    with pytest.raises(AppError) as exc:
        service.get_connection(db, "nope")
    assert exc.value.status_code == 404


def test_list_connections_filters_by_direction(db, principal):
    outbound = _make_connection(db, principal)
    inbound = BridgeConnection(
        tenant_id=DEFAULT_TENANT,
        connection_id=service.new_connection_id(),
        name="inbound",
        peer_base_url="https://peer.example",
        direction=service.DIRECTION_INBOUND,
        status=service.STATUS_CONNECTED,
    )
    db.add(inbound)
    db.commit()

    ids = {row.connection_id for row in service.list_connections(db, direction=service.DIRECTION_OUTBOUND)}
    assert outbound.connection_id in ids
    assert inbound.connection_id not in ids


# ---------------------------------------------------------------------------
# 状态流转与对外投影
# ---------------------------------------------------------------------------


def test_mark_status_truncates_and_clears_fields(db, principal):
    record = _make_connection(db, principal)

    service.mark_status(
        db,
        record,
        status=service.STATUS_ERROR,
        error="x" * 500,
        peer_instance_id="i" * 200,
        capabilities=["a", "b"],
    )
    assert record.status == service.STATUS_ERROR
    assert len(record.last_error) == 300
    assert len(record.peer_instance_id) == 120
    assert record.capabilities == ["a", "b"]

    # 不传 error 时清空，而不是留着上一次的陈旧错误
    service.mark_status(db, record, status=service.STATUS_CONNECTED)
    assert record.last_error is None
    assert record.last_seen_at is not None


def test_connection_read_never_exposes_secret_and_coerces_capabilities(db, principal):
    record = _make_connection(db, principal)
    record.capabilities = ["ok", 7]  # 历史行里可能混进非字符串
    read = service.connection_read(record, connected=True, latency_ms=12)

    assert read.connected is True and read.latency_ms == 12
    assert read.capabilities == ["ok", "7"]
    assert read.agent_prefix == f"bridge:{record.connection_id}:"
    assert "secret" not in read.model_dump()


# ---------------------------------------------------------------------------
# 对端响应投影
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (b'[{"id": "a"}]', [{"id": "a"}]),
        (b'{"items": [{"id": "b"}]}', [{"id": "b"}]),
        (b"not-json", []),
        (b"null", []),
        (b'{"items": "not-a-list"}', []),
    ],
)
def test_extract_items_tolerates_unknown_shapes(body, expected):
    assert service.extract_items(body) == expected


def test_agent_group_skips_unusable_items_and_prefixes_ids(db, principal):
    record = _make_connection(db, principal)
    body = (
        b'[{"id": "a1", "name": "A", "model": "m1"}, {"name": "no-id"}, "not-a-dict", '
        b'{"id": "a2", "timestamp": 3}]'
    )
    group = service.agent_group(record, body, connected=True)

    assert group.connected is True
    assert [agent.remote_id for agent in group.agents] == ["a1", "a2"]
    assert group.agents[0].id == f"bridge:{record.connection_id}:a1"
    assert group.agents[0].name == "A"
    assert group.agents[1].name == ""  # 缺字段不报错，投影成空串

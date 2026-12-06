"""多渠道网关：渠道 CRUD、平台验签、去重与后台投递。"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import time

import pytest
from prism_gateway import signing as wework
from prism_gateway import transports as delivery

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.entities import Channel, ChannelEvent, ChannelLink
from app.services.channels import runtime

SECRETS_KEY = base64.b64encode(b"c" * 32).decode()
DING_SECRET = "ding-app-secret"
WECOM_AES_KEY = base64.b64encode(b"w" * 32).decode()[:43]
WECHAT_AES_KEY = base64.b64encode(b"m" * 32).decode()[:43]


@pytest.fixture(autouse=True)
def channel_crypto(monkeypatch):
    monkeypatch.setattr(settings, "secrets_key", SECRETS_KEY, raising=False)
    monkeypatch.setattr(settings, "channel_rate_limit_per_minute", 0, raising=False)
    runtime.reset_manager()
    delivery.clear_token_cache()
    yield
    delivery.clear_token_cache()
    # 单例里存着在飞计数与实例缓存，用例之间必须清掉。
    runtime.reset_manager()


@pytest.fixture
def sent(monkeypatch):
    """记录出站请求；token 接口返回固定 token，其余返回成功。"""
    calls: list[dict] = []

    async def fake_request(
        method: str,
        url: str,
        *,
        params=None,
        json_body=None,
        headers=None,
    ):
        calls.append(
            {
                "method": method,
                "url": url,
                "params": params or {},
                "json": json_body or {},
                "headers": headers or {},
            }
        )
        if url.endswith("/oauth2/accessToken"):
            return {"accessToken": "ding-token", "expireIn": 7200}
        if url.endswith("/gettoken") or url.endswith("/cgi-bin/token"):
            return {"errcode": 0, "access_token": "test-token", "expires_in": 7200}
        return {"errcode": 0, "errmsg": "ok"}

    monkeypatch.setattr(delivery, "_request_json", fake_request)
    return calls


def _create(client, agent_id: str, **overrides):
    payload = {
        "kind": "dingtalk",
        "name": "钉钉机器人",
        "config": {"client_id": "ding-app", "client_secret": DING_SECRET},
    }
    payload.update(overrides)
    return client.post(f"/api/v1/agents/{agent_id}/channels", json=payload)


def _dingtalk_headers(secret: str = DING_SECRET, timestamp: str | None = None):
    ts = timestamp or str(int(time.time() * 1000))
    digest = hmac.new(secret.encode(), f"{ts}\n{secret}".encode(), hashlib.sha256).digest()
    return {"timestamp": ts, "sign": base64.b64encode(digest).decode()}


def _dingtalk_payload(**overrides):
    payload = {
        "msgtype": "text",
        "msgId": "msg-1",
        "text": {"content": "今天有什么安排"},
        "senderStaffId": "staff-1",
        "conversationId": "cid-1",
        "conversationType": "1",
        "sessionWebhook": "https://oapi.dingtalk.com/robot/sendBySession?session=abc",
    }
    payload.update(overrides)
    return payload


def _post_dingtalk(client, channel_id: str, payload=None, secret=DING_SECRET):
    return client.post(
        f"/api/v1/channels/{channel_id}/webhook",
        json=payload or _dingtalk_payload(),
        headers=_dingtalk_headers(secret),
    )


def _xml_text(text: str) -> str:
    return f"<xml><Content><![CDATA[{text}]]></Content></xml>"


def _wecom_message(content: str, msg_id: str = "1001") -> str:
    return (
        "<xml>"
        "<ToUserName><![CDATA[ww-corp]]></ToUserName>"
        "<FromUserName><![CDATA[user-1]]></FromUserName>"
        f"<CreateTime>{int(time.time())}</CreateTime>"
        "<MsgType><![CDATA[text]]></MsgType>"
        f"<Content><![CDATA[{content}]]></Content>"
        f"<MsgId>{msg_id}</MsgId>"
        "<AgentID>1000002</AgentID>"
        "</xml>"
    )


def _wecom_post(client, channel_id: str, content: str = "你好", msg_id: str = "1001"):
    inner = _wecom_message(content, msg_id)
    encrypted = wework.encrypt(inner, WECOM_AES_KEY, "ww-corp")
    timestamp, nonce = str(int(time.time())), "nonce-1"
    signature = wework.signature("wecom-token", timestamp, nonce, encrypted)
    body = f"<xml><Encrypt><![CDATA[{encrypted}]]></Encrypt></xml>"
    return client.post(
        f"/api/v1/channels/{channel_id}/webhook",
        content=body.encode(),
        params={
            "msg_signature": signature,
            "timestamp": timestamp,
            "nonce": nonce,
            "encrypt_type": "aes",
        },
        headers={"content-type": "text/xml"},
    )


# ---------------------------------------------------------------------------
# 管理面
# ---------------------------------------------------------------------------


def test_create_channel_never_returns_secret(client, agent):
    response = _create(client, agent["id"])
    assert response.status_code == 201, response.text
    body = response.json()

    assert body["kind"] == "dingtalk"
    assert body["enabled"] is True
    assert body["config"]["client_id"] == "ding-app"
    assert body["secrets_set"] == ["client_secret"]
    assert DING_SECRET not in response.text
    assert body["webhook_path"] == f"/api/v1/channels/{body['id']}/webhook"

    with SessionLocal() as db:
        row = db.get(Channel, body["id"])
        assert DING_SECRET not in row.config_json
        assert "enc:v1:" in row.config_json


def test_channel_kinds_are_listed(client):
    response = client.get("/api/v1/channel-kinds")
    assert response.status_code == 200
    kinds = {item["kind"]: item for item in response.json()}
    assert {"dingtalk", "wecom", "wechat", "feishu"} <= set(kinds)
    # 密码字段只声明，不在响应里出现值
    ding = kinds["dingtalk"]
    assert any(field["kind"] == "password" for field in ding["fields"])


def test_create_requires_secrets_key(client, agent, monkeypatch):
    monkeypatch.setattr(settings, "secrets_key", "", raising=False)
    response = _create(client, agent["id"])
    assert response.status_code == 503
    assert "SECRETS_KEY" in response.text


def test_invalid_config_is_rejected_without_echoing_secret(client, agent):
    response = _create(
        client,
        agent["id"],
        config={"client_secret": "super-secret-value"},
    )
    assert response.status_code == 422
    assert "super-secret-value" not in response.text


def test_duplicate_channel_name_conflicts(client, agent):
    assert _create(client, agent["id"]).status_code == 201
    assert _create(client, agent["id"]).status_code == 409


def test_update_blank_secret_keeps_old_value(client, agent, sent):
    created = _create(client, agent["id"]).json()
    patched = client.patch(
        f"/api/v1/agents/{agent['id']}/channels/{created['id']}",
        json={"config": {"client_id": "ding-app", "client_secret": ""}},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["secrets_set"] == ["client_secret"]

    # 旧 AppSecret 仍然能验签，说明空字符串没有把凭据清掉。
    response = _post_dingtalk(client, created["id"])
    assert response.status_code == 200, response.text


def test_channel_crud_is_rbac_and_tenant_scoped(client, agent, make_key, tenant_key):
    created = _create(client, agent["id"]).json()

    viewer = make_key("viewer")
    assert (
        client.get(
            f"/api/v1/agents/{agent['id']}/channels",
            headers={"Authorization": f"Bearer {viewer}"},
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/v1/agents/{agent['id']}/channels",
            json={
                "kind": "dingtalk",
                "name": "viewer-channel",
                "config": {"client_id": "x", "client_secret": "y"},
            },
            headers={"Authorization": f"Bearer {viewer}"},
        ).status_code
        == 403
    )

    other = tenant_key("tenant-channel")
    response = client.get(
        f"/api/v1/agents/{agent['id']}/channels/{created['id']}",
        headers={"Authorization": f"Bearer {other}"},
    )
    assert response.status_code == 404


def test_delete_channel(client, agent):
    created = _create(client, agent["id"]).json()
    response = client.delete(f"/api/v1/agents/{agent['id']}/channels/{created['id']}")
    assert response.status_code == 204
    assert client.get(f"/api/v1/agents/{agent['id']}/channels").json() == []


def test_probe_saved_dingtalk_channel(client, agent, sent):
    channel = _create(client, agent["id"]).json()
    response = client.post(f"/api/v1/agents/{agent['id']}/channels/{channel['id']}/probe")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is True
    assert body["latency_ms"] >= 0
    assert "access_token" in body["detail"]

    oauth_calls = [call for call in sent if call["url"].endswith("/oauth2/accessToken")]
    assert len(oauth_calls) == 1
    assert oauth_calls[0]["json"] == {
        "appKey": "ding-app",
        "appSecret": DING_SECRET,
    }
    assert DING_SECRET not in response.text


def test_probe_reports_invalid_credentials_without_leaking_secret(client, agent, monkeypatch):
    channel = _create(client, agent["id"]).json()

    async def fake_request(method, url, *, params=None, json_body=None, headers=None):
        return {"code": "InvalidAuthentication", "message": "appSecret is invalid"}

    monkeypatch.setattr(delivery, "_request_json", fake_request)
    response = client.post(f"/api/v1/agents/{agent['id']}/channels/{channel['id']}/probe")
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    assert "appSecret is invalid" in body["detail"]
    assert DING_SECRET not in response.text


def test_probe_draft_reuses_saved_secret(client, agent, sent):
    channel = _create(client, agent["id"]).json()
    response = client.post(
        f"/api/v1/agents/{agent['id']}/channels/probe",
        json={
            "kind": "dingtalk",
            "config": {"client_id": "ding-app", "client_secret": ""},
            "channel_id": channel["id"],
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["ok"] is True

    oauth_calls = [call for call in sent if call["url"].endswith("/oauth2/accessToken")]
    assert oauth_calls[0]["json"]["appSecret"] == DING_SECRET


def test_probe_requires_write_permission(client, agent, make_key):
    channel = _create(client, agent["id"]).json()
    viewer = make_key("viewer")
    response = client.post(
        f"/api/v1/agents/{agent['id']}/channels/{channel['id']}/probe",
        headers={"Authorization": f"Bearer {viewer}"},
    )
    assert response.status_code == 403


def test_push_dingtalk_message_without_agent_run(client, agent, sent):
    channel = _create(client, agent["id"]).json()
    response = client.post(
        f"/api/v1/agents/{agent['id']}/channels/{channel['id']}/messages",
        json={"external_user_id": "staff-9", "text": "部署完成了"},
    )
    assert response.status_code == 204, response.text

    oauth_calls = [call for call in sent if call["url"].endswith("/oauth2/accessToken")]
    push_calls = [call for call in sent if call["url"].endswith("/batchSend")]
    assert oauth_calls and push_calls
    push = push_calls[0]
    assert push["json"]["userIds"] == ["staff-9"]
    assert "部署完成了" in push["json"]["msgParam"]
    assert push["headers"]["x-acs-dingtalk-access-token"] == "ding-token"

    with SessionLocal() as db:
        assert db.query(ChannelLink).count() == 0


def test_push_wecom_message_uses_application_api(client, agent, sent):
    channel = _create_wecom(client, agent["id"]).json()
    response = client.post(
        f"/api/v1/agents/{agent['id']}/channels/{channel['id']}/messages",
        json={"external_user_id": "user-9", "text": "提醒"},
    )
    assert response.status_code == 204, response.text
    send_calls = [call for call in sent if call["url"].endswith("/message/send")]
    assert send_calls and send_calls[0]["json"]["touser"] == "user-9"
    assert send_calls[0]["json"]["agentid"] == 1000002


def test_push_disabled_channel_is_rejected(client, agent):
    channel = _create(client, agent["id"]).json()
    client.patch(
        f"/api/v1/agents/{agent['id']}/channels/{channel['id']}",
        json={"enabled": False},
    )
    response = client.post(
        f"/api/v1/agents/{agent['id']}/channels/{channel['id']}/messages",
        json={"external_user_id": "staff-9", "text": "x"},
    )
    assert response.status_code == 409


def test_push_platform_error_maps_to_502(client, agent, monkeypatch):
    channel = _create(client, agent["id"]).json()

    async def fake_request(method, url, *, params=None, json_body=None, headers=None):
        if url.endswith("/oauth2/accessToken"):
            return {"accessToken": "ding-token", "expireIn": 7200}
        return {"errcode": 40003, "errmsg": "invalid user"}

    monkeypatch.setattr(delivery, "_request_json", fake_request)
    response = client.post(
        f"/api/v1/agents/{agent['id']}/channels/{channel['id']}/messages",
        json={"external_user_id": "missing", "text": "x"},
    )
    assert response.status_code == 502
    assert response.json()["error"]["code"] == "channel_delivery_failed"
    assert DING_SECRET not in response.text


# ---------------------------------------------------------------------------
# 钉钉
# ---------------------------------------------------------------------------


def test_dingtalk_message_runs_agent_and_replies(client, agent, sent):
    channel = _create(client, agent["id"]).json()
    response = _post_dingtalk(client, channel["id"])
    assert response.status_code == 200, response.text

    assert len(sent) == 1
    call = sent[0]
    assert call["url"].startswith("https://oapi.dingtalk.com/")
    assert call["json"]["msgtype"] == "text"
    assert call["json"]["text"]["content"]

    with SessionLocal() as db:
        link = db.query(ChannelLink).one()
        assert link.channel == f"dingtalk:{channel['id'][:16]}"
        assert link.external_user_id == "staff-1"
        event = db.query(ChannelEvent).one()
        assert event.status == "succeeded"
        assert event.run_id.startswith("run_")


def test_dingtalk_invalid_signature_is_rejected(client, agent, sent):
    channel = _create(client, agent["id"]).json()
    response = client.post(
        f"/api/v1/channels/{channel['id']}/webhook",
        json=_dingtalk_payload(),
        headers=_dingtalk_headers("wrong-secret"),
    )
    assert response.status_code == 401
    assert sent == []
    with SessionLocal() as db:
        assert db.query(ChannelLink).count() == 0


def test_dingtalk_duplicate_message_is_idempotent(client, agent, sent):
    channel = _create(client, agent["id"]).json()
    assert _post_dingtalk(client, channel["id"]).status_code == 200
    assert _post_dingtalk(client, channel["id"]).status_code == 200

    assert len(sent) == 1
    with SessionLocal() as db:
        assert db.query(ChannelEvent).count() == 1
        assert db.query(ChannelLink).count() == 1


def test_dingtalk_ignores_non_text_events(client, agent, sent):
    channel = _create(client, agent["id"]).json()
    response = _post_dingtalk(client, channel["id"], payload=_dingtalk_payload(msgtype="event"))
    assert response.status_code == 200
    assert sent == []


def test_dingtalk_non_text_replies_without_running_agent(client, agent, sent):
    channel = _create(client, agent["id"]).json()
    payload = _dingtalk_payload(msgtype="picture", text={"content": ""})
    response = _post_dingtalk(client, channel["id"], payload=payload)
    assert response.status_code == 200

    assert len(sent) == 1
    assert sent[0]["json"]["msgtype"] == "text"
    assert "图片" in sent[0]["json"]["text"]["content"]

    with SessionLocal() as db:
        event = db.query(ChannelEvent).one()
        assert event.status == "succeeded"
        assert event.run_id is None
        assert db.query(ChannelLink).count() == 0


def test_disabled_channel_rejects_callback(client, agent, sent):
    channel = _create(client, agent["id"]).json()
    client.patch(
        f"/api/v1/agents/{agent['id']}/channels/{channel['id']}",
        json={"enabled": False},
    )
    response = _post_dingtalk(client, channel["id"])
    assert response.status_code == 404
    assert sent == []


def test_dingtalk_events_are_observable(client, agent, sent):
    channel = _create(client, agent["id"]).json()
    _post_dingtalk(client, channel["id"])

    response = client.get(f"/api/v1/agents/{agent['id']}/channels/{channel['id']}/events")
    assert response.status_code == 200, response.text
    events = response.json()
    assert len(events) == 1
    assert events[0]["status"] == "succeeded"
    assert events[0]["event_id"] == "msg-1"
    assert events[0]["run_id"].startswith("run_")
    # 排障接口只给状态，不给消息正文
    assert "今天有什么安排" not in response.text


def test_inbound_is_audited_without_message_text(client, agent, sent):
    channel = _create(client, agent["id"]).json()
    _post_dingtalk(client, channel["id"])

    logs = client.get("/api/v1/audit-logs", params={"action": "channel.inbound"}).json()
    assert logs["total"] == 1
    detail = logs["items"][0]["detail"]
    assert detail["channel_id"] == channel["id"]
    assert "今天有什么安排" not in str(detail)


# ---------------------------------------------------------------------------
# 企业微信
# ---------------------------------------------------------------------------


def _create_wecom(client, agent_id: str, name: str = "企微"):
    return _create(
        client,
        agent_id,
        kind="wecom",
        name=name,
        config={
            "corp_id": "ww-corp",
            "corp_secret": "corp-secret",
            "agent_id": 1000002,
            "token": "wecom-token",
            "encoding_aes_key": WECOM_AES_KEY,
        },
    )


def test_wecom_url_verification_decrypts_echostr(client, agent):
    channel = _create_wecom(client, agent["id"]).json()
    echostr = wework.encrypt("verify-ok", WECOM_AES_KEY, "ww-corp")
    timestamp, nonce = str(int(time.time())), "n-1"
    response = client.get(
        f"/api/v1/channels/{channel['id']}/webhook",
        params={
            "msg_signature": wework.signature("wecom-token", timestamp, nonce, echostr),
            "timestamp": timestamp,
            "nonce": nonce,
            "echostr": echostr,
        },
    )
    assert response.status_code == 200
    assert response.text == "verify-ok"


def test_wecom_message_uses_access_token_and_sends(client, agent, sent):
    channel = _create_wecom(client, agent["id"]).json()
    response = _wecom_post(client, channel["id"], content="报销怎么走")
    assert response.status_code == 200, response.text

    token_calls = [call for call in sent if call["url"].endswith("/gettoken")]
    send_calls = [call for call in sent if call["url"].endswith("/message/send")]
    assert token_calls and send_calls
    payload = send_calls[0]["json"]
    assert payload["touser"] == "user-1"
    assert payload["agentid"] == 1000002
    assert payload["text"]["content"]
    assert send_calls[0]["params"]["access_token"] == "test-token"


def test_wecom_bad_signature_is_rejected(client, agent, sent):
    channel = _create_wecom(client, agent["id"]).json()
    inner = _wecom_message("x")
    encrypted = wework.encrypt(inner, WECOM_AES_KEY, "ww-corp")
    response = client.post(
        f"/api/v1/channels/{channel['id']}/webhook",
        content=f"<xml><Encrypt><![CDATA[{encrypted}]]></Encrypt></xml>".encode(),
        params={
            "msg_signature": "bad-signature",
            "timestamp": str(int(time.time())),
            "nonce": "n",
        },
        headers={"content-type": "text/xml"},
    )
    assert response.status_code == 403
    assert sent == []


def test_wecom_wrong_corp_id_fails_decryption(client, agent, sent):
    channel = _create_wecom(client, agent["id"]).json()
    inner = _wecom_message("x")
    encrypted = wework.encrypt(inner, WECOM_AES_KEY, "another-corp")
    timestamp, nonce = str(int(time.time())), "n"
    signature = wework.signature("wecom-token", timestamp, nonce, encrypted)
    response = client.post(
        f"/api/v1/channels/{channel['id']}/webhook",
        content=f"<xml><Encrypt><![CDATA[{encrypted}]]></Encrypt></xml>".encode(),
        params={"msg_signature": signature, "timestamp": timestamp, "nonce": nonce},
        headers={"content-type": "text/xml"},
    )
    assert response.status_code == 400
    assert sent == []


# ---------------------------------------------------------------------------
# 微信公众号
# ---------------------------------------------------------------------------


def _create_wechat(client, agent_id: str, *, aes: bool, name: str = "公众号"):
    config = {
        "app_id": "wx-app",
        "app_secret": "wx-secret",
        "token": "wx-token",
    }
    if aes:
        config["encoding_aes_key"] = WECHAT_AES_KEY
    return _create(client, agent_id, kind="wechat", name=name, config=config)


def test_wechat_url_verification(client, agent):
    channel = _create_wechat(client, agent["id"], aes=False).json()
    timestamp, nonce = str(int(time.time())), "n"
    response = client.get(
        f"/api/v1/channels/{channel['id']}/webhook",
        params={
            "signature": wework.signature("wx-token", timestamp, nonce),
            "timestamp": timestamp,
            "nonce": nonce,
            "echostr": "echo-123",
        },
    )
    assert response.status_code == 200
    assert response.text == "echo-123"


def test_wechat_plain_message_sends_reply(client, agent, sent):
    channel = _create_wechat(client, agent["id"], aes=False).json()
    timestamp, nonce = str(int(time.time())), "n"
    body = (
        "<xml>"
        "<ToUserName><![CDATA[gh_account]]></ToUserName>"
        "<FromUserName><![CDATA[openid-1]]></FromUserName>"
        f"<CreateTime>{int(time.time())}</CreateTime>"
        "<MsgType><![CDATA[text]]></MsgType>"
        "<Content><![CDATA[你好]]></Content>"
        "<MsgId>9001</MsgId>"
        "</xml>"
    )
    response = client.post(
        f"/api/v1/channels/{channel['id']}/webhook",
        content=body.encode(),
        params={
            "signature": wework.signature("wx-token", timestamp, nonce),
            "timestamp": timestamp,
            "nonce": nonce,
        },
        headers={"content-type": "text/xml"},
    )
    assert response.status_code == 200, response.text

    token_calls = [call for call in sent if call["url"].endswith("/cgi-bin/token")]
    send_calls = [call for call in sent if call["url"].endswith("/custom/send")]
    assert token_calls and send_calls
    assert send_calls[0]["json"]["touser"] == "openid-1"


def test_wechat_safe_mode_decrypts_and_replies(client, agent, sent):
    channel = _create_wechat(client, agent["id"], aes=True).json()
    inner = (
        "<xml>"
        "<ToUserName><![CDATA[gh_account]]></ToUserName>"
        "<FromUserName><![CDATA[openid-2]]></FromUserName>"
        "<MsgType><![CDATA[text]]></MsgType>"
        "<Content><![CDATA[安全模式]]></Content>"
        "<MsgId>9002</MsgId>"
        "</xml>"
    )
    encrypted = wework.encrypt(inner, WECHAT_AES_KEY, "wx-app")
    timestamp, nonce = str(int(time.time())), "n"
    response = client.post(
        f"/api/v1/channels/{channel['id']}/webhook",
        content=f"<xml><Encrypt><![CDATA[{encrypted}]]></Encrypt></xml>".encode(),
        params={
            "msg_signature": wework.signature("wx-token", timestamp, nonce, encrypted),
            "timestamp": timestamp,
            "nonce": nonce,
            "encrypt_type": "aes",
        },
        headers={"content-type": "text/xml"},
    )
    assert response.status_code == 200, response.text
    send_calls = [call for call in sent if call["url"].endswith("/custom/send")]
    assert send_calls and send_calls[0]["json"]["touser"] == "openid-2"


def test_wechat_bad_signature_is_rejected(client, agent, sent):
    channel = _create_wechat(client, agent["id"], aes=False).json()
    body = (
        "<xml><FromUserName><![CDATA[openid-1]]></FromUserName>"
        "<MsgType><![CDATA[text]]></MsgType><Content><![CDATA[x]]></Content></xml>"
    )
    response = client.post(
        f"/api/v1/channels/{channel['id']}/webhook",
        content=body.encode(),
        params={
            "signature": "bad",
            "timestamp": str(int(time.time())),
            "nonce": "n",
        },
        headers={"content-type": "text/xml"},
    )
    assert response.status_code == 403
    assert sent == []


# ---------------------------------------------------------------------------
# 调度：闸门与超时（宿主侧的翻译）
# ---------------------------------------------------------------------------


def test_inbound_is_rejected_when_inflight_is_full(client, agent, monkeypatch):
    """在飞满了要回 503 + Retry-After，而不是 200 丢弃或静默排队。"""
    monkeypatch.setattr(settings, "channel_gateway_max_inflight", 1, raising=False)
    runtime.reset_manager()
    channel = _create(client, agent["id"]).json()

    manager = runtime.get_manager()
    held = manager.admission(channel["id"])
    try:
        response = _post_dingtalk(client, channel["id"])
    finally:
        held.release()

    assert response.status_code == 503
    assert response.headers["Retry-After"] == "1"
    # 没排队就不该落 channel_events：平台重试时才会重新走一遍。
    with SessionLocal() as db:
        assert db.query(ChannelEvent).count() == 0


def test_inbound_timeout_marks_event_failed(client, agent, monkeypatch):
    """超时不能让它无声停在 received：事件必须落 failed 并带上原因。"""
    from app.services.channels import webhook as webhook_module

    monkeypatch.setattr(settings, "channel_gateway_timeout_seconds", 0.05, raising=False)
    runtime.reset_manager()
    channel = _create(client, agent["id"]).json()

    async def slow_inbound(*args, **kwargs):
        await asyncio.sleep(1)
        raise AssertionError("超时后不应该再被调用")

    monkeypatch.setattr(webhook_module, "handle_inbound", slow_inbound)

    response = _post_dingtalk(client, channel["id"])
    assert response.status_code == 200

    with SessionLocal() as db:
        event = db.query(ChannelEvent).one()
        assert event.status == "failed"
        assert "超时" in event.error

    # 名额必须还回去，否则下一次回调会被自己的超时挡住。
    assert runtime.get_manager().inflight(channel["id"]) == 0

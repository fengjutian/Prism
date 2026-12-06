"""三个内置适配器的解析路径（纯函数级，不联网）。"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time

import pytest
from pydantic import BaseModel

from prism_gateway import ConfigError, Forbidden, Unauthorized, registry, signing

DING_SECRET = "ding-app-secret"
WECOM_AES_KEY = base64.b64encode(b"w" * 32).decode()[:43]
WECHAT_AES_KEY = base64.b64encode(b"m" * 32).decode()[:43]


def _ding_headers(secret: str = DING_SECRET, timestamp: str | None = None) -> dict[str, str]:
    ts = timestamp or str(int(time.time() * 1000))
    digest = hmac.new(secret.encode(), f"{ts}\n{secret}".encode(), hashlib.sha256).digest()
    return {"timestamp": ts, "sign": base64.b64encode(digest).decode()}


def _dingtalk_payload(**overrides) -> bytes:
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
    return json.dumps(payload).encode()


def _dingtalk(**overrides):
    config = {"client_id": "ding-app", "client_secret": DING_SECRET}
    config.update(overrides)
    return registry.build("dingtalk", config, channel_id="c1")


def test_registry_lists_builtin_kinds():
    assert {"dingtalk", "wecom", "wechat"} <= set(registry.channel_kinds())


def test_unknown_kind_is_a_config_error():
    with pytest.raises(ConfigError, match="未知渠道类型"):
        registry.build("nope", {})


def test_duplicate_kind_registration_is_rejected():
    from prism_gateway import BaseChannel

    class CloneDingTalk(BaseChannel):
        kind = "dingtalk"
        label = "Clone"
        description = "clone"

    with pytest.raises(ValueError, match="已经注册过"):
        registry.register(CloneDingTalk)


def test_register_channel_kind_aliases_register():
    from prism_gateway import BaseChannel, register_channel_kind

    class ThirdParty(BaseChannel):
        kind = "third_party"
        label = "第三方"
        description = "third party"
        config_model = BaseModel

    assert register_channel_kind(ThirdParty) is ThirdParty
    assert registry.get_channel_class("third_party") is ThirdParty

    class Clone(ThirdParty):
        pass

    with pytest.raises(ValueError, match="已经注册过"):
        register_channel_kind(Clone)


def test_validate_config_does_not_echo_secrets():
    with pytest.raises(ConfigError) as excinfo:
        registry.build("dingtalk", {"client_secret": "super-secret-value"})
    assert "super-secret-value" not in str(excinfo.value)
    details = excinfo.value.details or []
    assert all("input" not in item for item in details)


def test_dingtalk_parses_text_message():
    channel = _dingtalk()
    message = channel.parse_inbound(headers=_ding_headers(), query={}, body=_dingtalk_payload())
    assert message is not None
    assert message.event_id == "msg-1"
    assert message.text == "今天有什么安排"
    assert message.subject.external_id == "staff-1"
    assert message.reply_context["session_webhook"].startswith("https://oapi.dingtalk.com/")


def test_dingtalk_ignores_non_text_events():
    channel = _dingtalk()
    body = _dingtalk_payload(msgtype="event")
    assert channel.parse_inbound(headers=_ding_headers(), query={}, body=body) is None


def test_dingtalk_marks_picture_as_unsupported():
    channel = _dingtalk()
    body = _dingtalk_payload(msgtype="picture", picture={"downloadCode": "dc-1"})
    message = channel.parse_inbound(headers=_ding_headers(), query={}, body=body)
    assert message is not None
    assert message.text == ""
    assert message.unsupported_parts == ("image",)
    assert message.subject.external_id == "staff-1"
    assert message.parts[0].ref == "dc-1"


def test_dingtalk_downloads_picture(monkeypatch):
    import asyncio

    from prism_gateway import ContentPart, transports

    channel = _dingtalk()

    async def fake_token(**kwargs):
        return "token"

    async def fake_post_json(url, payload, *, headers=None, operation=""):
        assert payload["downloadCode"] == "dc-1"
        return {"downloadUrl": "https://down.dingtalk.com/a.jpg"}

    async def fake_get_bytes(url, *, headers=None, params=None):
        return b"\xff\xd8data", "image/jpeg"

    monkeypatch.setattr(channel, "_access_token", fake_token)
    monkeypatch.setattr(transports, "post_json", fake_post_json)
    monkeypatch.setattr(transports, "get_bytes", fake_get_bytes)
    media = asyncio.run(channel.download_media(ContentPart(kind="image", ref="dc-1")))
    assert media is not None
    assert media.media_type == "image/jpeg"


def test_dingtalk_rejects_bad_signature():
    channel = _dingtalk()
    with pytest.raises(Unauthorized):
        channel.parse_inbound(headers=_ding_headers("wrong-secret"), query={}, body=_dingtalk_payload())


def test_dingtalk_rejects_missing_signature_headers():
    channel = _dingtalk()
    with pytest.raises(Unauthorized):
        channel.parse_inbound(headers={}, query={}, body=_dingtalk_payload())


def test_dingtalk_rejects_stale_timestamp():
    channel = _dingtalk()
    stale = str(int((time.time() - 7200) * 1000))
    with pytest.raises(Unauthorized):
        channel.parse_inbound(headers=_ding_headers(timestamp=stale), query={}, body=_dingtalk_payload())


def _wecom():
    return registry.build(
        "wecom",
        {
            "corp_id": "ww-corp",
            "corp_secret": "corp-secret",
            "agent_id": 1000002,
            "token": "wecom-token",
            "encoding_aes_key": WECOM_AES_KEY,
        },
        channel_id="c2",
    )


def _wecom_message(content: str = "你好", msg_id: str = "1001") -> str:
    return (
        "<xml>"
        "<ToUserName><![CDATA[ww-corp]]></ToUserName>"
        "<FromUserName><![CDATA[user-1]]></FromUserName>"
        "<MsgType><![CDATA[text]]></MsgType>"
        f"<Content><![CDATA[{content}]]></Content>"
        f"<MsgId>{msg_id}</MsgId>"
        "</xml>"
    )


def test_wecom_url_verification_decrypts_echostr():
    channel = _wecom()
    echostr = signing.encrypt("verify-ok", WECOM_AES_KEY, "ww-corp")
    ts, nonce = str(int(time.time())), "n-1"
    challenge = channel.verify(
        query={
            "msg_signature": signing.signature("wecom-token", ts, nonce, echostr),
            "timestamp": ts,
            "nonce": nonce,
            "echostr": echostr,
        }
    )
    assert challenge is not None
    assert challenge.body == "verify-ok"


def test_wecom_parses_encrypted_message():
    channel = _wecom()
    encrypted = signing.encrypt(_wecom_message(), WECOM_AES_KEY, "ww-corp")
    ts, nonce = str(int(time.time())), "n-1"
    message = channel.parse_inbound(
        headers={},
        query={
            "msg_signature": signing.signature("wecom-token", ts, nonce, encrypted),
            "timestamp": ts,
            "nonce": nonce,
        },
        body=f"<xml><Encrypt><![CDATA[{encrypted}]]></Encrypt></xml>".encode(),
    )
    assert message is not None
    assert message.text == "你好"
    assert message.subject.external_id == "user-1"


def test_wecom_marks_image_as_unsupported():
    channel = _wecom()
    inner = (
        "<xml>"
        "<ToUserName><![CDATA[ww-corp]]></ToUserName>"
        "<FromUserName><![CDATA[user-1]]></FromUserName>"
        "<MsgType><![CDATA[image]]></MsgType>"
        "<PicUrl><![CDATA[https://example.invalid/a.png]]></PicUrl>"
        "<MediaId><![CDATA[media-1]]></MediaId>"
        "<MsgId>1002</MsgId>"
        "</xml>"
    )
    encrypted = signing.encrypt(inner, WECOM_AES_KEY, "ww-corp")
    ts, nonce = str(int(time.time())), "n-1"
    message = channel.parse_inbound(
        headers={},
        query={
            "msg_signature": signing.signature("wecom-token", ts, nonce, encrypted),
            "timestamp": ts,
            "nonce": nonce,
        },
        body=f"<xml><Encrypt><![CDATA[{encrypted}]]></Encrypt></xml>".encode(),
    )
    assert message is not None
    assert message.text == ""
    assert message.unsupported_parts == ("image",)
    assert message.subject.external_id == "user-1"
    assert message.parts[0].ref == "media-1"


def test_wecom_downloads_image(monkeypatch):
    import asyncio

    from prism_gateway import transports

    async def fake_get_bytes(url, *, headers=None, params=None):
        assert params["media_id"] == "media-1"
        return b"\xff\xd8\xffdata", "image/jpeg"

    async def fake_token(*args, **kwargs):
        return "token"

    channel = _wecom()
    monkeypatch.setattr(transports, "get_bytes", fake_get_bytes)
    monkeypatch.setattr(channel, "_token", fake_token)
    from prism_gateway import ContentPart

    media = asyncio.run(channel.download_media(ContentPart(kind="image", ref="media-1")))
    assert media is not None
    assert media.media_type == "image/jpeg"


def test_wecom_rejects_bad_signature():
    channel = _wecom()
    encrypted = signing.encrypt(_wecom_message(), WECOM_AES_KEY, "ww-corp")
    with pytest.raises(Forbidden):
        channel.parse_inbound(
            headers={},
            query={
                "msg_signature": "bad",
                "timestamp": str(int(time.time())),
                "nonce": "n",
            },
            body=f"<xml><Encrypt><![CDATA[{encrypted}]]></Encrypt></xml>".encode(),
        )


def _wechat(*, aes: bool):
    config = {"app_id": "wx-app", "app_secret": "wx-secret", "token": "wx-token"}
    if aes:
        config["encoding_aes_key"] = WECHAT_AES_KEY
    return registry.build("wechat", config, channel_id="c3")


def test_wechat_plain_message_parses():
    channel = _wechat(aes=False)
    ts, nonce = str(int(time.time())), "n"
    body = (
        "<xml>"
        "<FromUserName><![CDATA[openid-1]]></FromUserName>"
        "<MsgType><![CDATA[text]]></MsgType>"
        "<Content><![CDATA[你好]]></Content>"
        "<MsgId>9001</MsgId>"
        "</xml>"
    )
    message = channel.parse_inbound(
        headers={},
        query={"signature": signing.signature("wx-token", ts, nonce), "timestamp": ts, "nonce": nonce},
        body=body.encode(),
    )
    assert message is not None
    assert message.subject.external_id == "openid-1"


def test_wechat_marks_voice_as_unsupported():
    channel = _wechat(aes=False)
    ts, nonce = str(int(time.time())), "n"
    body = (
        "<xml>"
        "<FromUserName><![CDATA[openid-1]]></FromUserName>"
        "<MsgType><![CDATA[voice]]></MsgType>"
        "<MediaId><![CDATA[media-2]]></MediaId>"
        "<MsgId>9003</MsgId>"
        "</xml>"
    )
    message = channel.parse_inbound(
        headers={},
        query={"signature": signing.signature("wx-token", ts, nonce), "timestamp": ts, "nonce": nonce},
        body=body.encode(),
    )
    assert message is not None
    assert message.text == ""
    assert message.unsupported_parts == ("audio",)
    assert message.subject.external_id == "openid-1"


def test_wechat_parses_image_and_downloads_pic_url(monkeypatch):
    import asyncio

    from prism_gateway import ContentPart, transports

    channel = _wechat(aes=False)
    ts, nonce = str(int(time.time())), "n"
    body = (
        "<xml>"
        "<FromUserName><![CDATA[openid-1]]></FromUserName>"
        "<MsgType><![CDATA[image]]></MsgType>"
        "<PicUrl><![CDATA[https://mmbiz.qpic.cn/a.png]]></PicUrl>"
        "<MediaId><![CDATA[media-3]]></MediaId>"
        "<MsgId>9004</MsgId>"
        "</xml>"
    )
    message = channel.parse_inbound(
        headers={},
        query={"signature": signing.signature("wx-token", ts, nonce), "timestamp": ts, "nonce": nonce},
        body=body.encode(),
    )
    assert message is not None
    assert message.parts[0].ref == "https://mmbiz.qpic.cn/a.png"
    assert message.unsupported_parts == ("image",)

    async def fake_get_bytes(url, *, headers=None, params=None):
        assert url == "https://mmbiz.qpic.cn/a.png"
        return b"\x89PNGdata", "image/png"

    monkeypatch.setattr(transports, "get_bytes", fake_get_bytes)
    media = asyncio.run(channel.download_media(ContentPart(kind="image", ref="https://mmbiz.qpic.cn/a.png")))
    assert media is not None
    assert media.media_type == "image/png"


def test_wechat_safe_mode_parses():
    channel = _wechat(aes=True)
    inner = (
        "<xml>"
        "<FromUserName><![CDATA[openid-2]]></FromUserName>"
        "<MsgType><![CDATA[text]]></MsgType>"
        "<Content><![CDATA[安全模式]]></Content>"
        "<MsgId>9002</MsgId>"
        "</xml>"
    )
    encrypted = signing.encrypt(inner, WECHAT_AES_KEY, "wx-app")
    ts, nonce = str(int(time.time())), "n"
    message = channel.parse_inbound(
        headers={},
        query={
            "msg_signature": signing.signature("wx-token", ts, nonce, encrypted),
            "timestamp": ts,
            "nonce": nonce,
        },
        body=f"<xml><Encrypt><![CDATA[{encrypted}]]></Encrypt></xml>".encode(),
    )
    assert message is not None
    assert message.text == "安全模式"


def test_wechat_safe_mode_without_key_is_rejected():
    channel = _wechat(aes=False)
    ts, nonce = str(int(time.time())), "n"
    with pytest.raises(Exception, match="EncodingAESKey"):
        channel.parse_inbound(
            headers={},
            query={"signature": "x", "timestamp": ts, "nonce": nonce},
            body=b"<xml><Encrypt><![CDATA[abc]]></Encrypt></xml>",
        )

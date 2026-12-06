"""飞书适配器：加密回调、URL 验证、群聊 @ 与回复。"""

from __future__ import annotations

import asyncio
import json
import time

import pytest

from prism_gateway import Forbidden, OutboundContent, transports
from prism_gateway.channels import feishu_crypto
from prism_gateway.registry import build

ENCRYPT_KEY = "feishu-encrypt-key"
TOKEN = "verification-token"


def _channel(**overrides):
    config = {
        "app_id": "cli_app",
        "app_secret": "app-secret",
        "encrypt_key": ENCRYPT_KEY,
        "verification_token": TOKEN,
        "bot_open_id": "ou_bot",
    }
    config.update(overrides)
    return build("feishu", config, channel_id="c4")


def _signed(body: bytes, *, key: str = ENCRYPT_KEY, timestamp: str | None = None) -> dict[str, str]:
    ts = timestamp or str(int(time.time()))
    nonce = "nonce-1"
    return {
        "X-Lark-Request-Timestamp": ts,
        "X-Lark-Request-Nonce": nonce,
        "X-Lark-Signature": feishu_crypto.signature(key, ts, nonce, body),
    }


def _encrypted(payload: dict) -> bytes:
    cipher = feishu_crypto.encrypt(json.dumps(payload, ensure_ascii=False), ENCRYPT_KEY)
    return json.dumps({"encrypt": cipher}).encode()


def _event(
    *,
    chat_type: str = "p2p",
    message_type: str = "text",
    text: str = "你好",
    mentions=None,
    content: dict | None = None,
) -> dict:
    return {
        "schema": "2.0",
        "header": {
            "event_id": "evt-1",
            "event_type": "im.message.receive_v1",
            "token": TOKEN,
        },
        "event": {
            "sender": {"sender_id": {"open_id": "ou_user"}},
            "message": {
                "message_id": "om_1",
                "chat_id": "oc_1",
                "chat_type": chat_type,
                "message_type": message_type,
                "content": json.dumps(content if content is not None else {"text": text}, ensure_ascii=False),
                "mentions": mentions or [],
            },
        },
    }


def test_feishu_url_verification_returns_challenge():
    channel = _channel()
    body = _encrypted({"type": "url_verification", "challenge": "abc", "token": TOKEN})
    result = channel.verify_callback(headers=_signed(body), body=body)
    assert result is not None
    assert json.loads(result.body) == {"challenge": "abc"}
    assert result.media_type == "application/json"


def test_feishu_rejects_bad_signature():
    channel = _channel()
    body = _encrypted(_event())
    with pytest.raises(Forbidden):
        channel.parse_inbound(headers=_signed(body, key="wrong"), query={}, body=body)


def test_feishu_rejects_wrong_verification_token():
    channel = _channel()
    payload = _event()
    payload["header"]["token"] = "wrong"
    body = _encrypted(payload)
    with pytest.raises(Forbidden):
        channel.parse_inbound(headers=_signed(body), query={}, body=body)


def test_feishu_parses_private_text():
    channel = _channel()
    body = _encrypted(_event())
    message = channel.parse_inbound(headers=_signed(body), query={}, body=body)
    assert message is not None
    assert message.text == "你好"
    assert message.subject.external_id == "ou_user"
    assert message.subject.is_group is False


def test_feishu_group_mention_sets_metadata():
    channel = _channel()
    body = _encrypted(
        _event(
            chat_type="group",
            text="@_user_1 帮我查一下",
            mentions=[{"id": {"open_id": "ou_bot"}}],
        )
    )
    message = channel.parse_inbound(headers=_signed(body), query={}, body=body)
    assert message is not None
    assert message.text == "帮我查一下"
    assert message.subject.is_group is True
    assert message.subject.metadata["mentioned"] is True


def test_feishu_group_without_mention_is_reported_not_dropped():
    channel = _channel()
    body = _encrypted(_event(chat_type="group", text="随便聊聊"))
    message = channel.parse_inbound(headers=_signed(body), query={}, body=body)
    assert message is not None
    assert message.subject.is_group is True
    assert message.subject.metadata["mentioned"] is False


def test_feishu_image_is_unsupported():
    channel = _channel()
    body = _encrypted(_event(message_type="image", content={"image_key": "img_1"}))
    message = channel.parse_inbound(headers=_signed(body), query={}, body=body)
    assert message is not None
    assert message.unsupported_parts == ("image",)
    assert message.parts[0].kind == "image"
    assert message.parts[0].ref == "img_1"


def test_feishu_downloads_image(monkeypatch):
    channel = _channel()
    payload = _event(message_type="image", content={"image_key": "img_1"})
    body = _encrypted(payload)
    message = channel.parse_inbound(headers=_signed(body), query={}, body=body)
    assert message is not None
    calls: list[dict] = []

    async def fake_get_bytes(url, *, headers=None, params=None):
        calls.append({"url": url, "headers": headers, "params": params})
        return b"\x89PNG\r\n\x1a\nfake", "image/png"

    async def fake_token():
        return "tenant-token"

    monkeypatch.setattr("prism_gateway.channels.feishu.transports.get_bytes", fake_get_bytes)
    monkeypatch.setattr(channel, "_token", fake_token)
    media = asyncio.run(channel.download_media(message.parts[0]))
    assert media is not None
    assert media.media_type == "image/png"
    assert calls[0]["params"] == {"type": "message"}
    assert calls[0]["headers"]["Authorization"] == "Bearer tenant-token"


def test_feishu_reply_uses_message_reply_endpoint(monkeypatch):
    channel = _channel()
    body = _encrypted(_event())
    message = channel.parse_inbound(headers=_signed(body), query={}, body=body)
    assert message is not None
    calls: list[dict] = []

    async def fake_request(method, url, *, params=None, json_body=None, headers=None):
        calls.append({"method": method, "url": url, "params": params, "json": json_body, "headers": headers})
        if url.endswith("/tenant_access_token/internal"):
            return {"code": 0, "tenant_access_token": "tenant-token", "expire": 7200}
        return {"code": 0, "data": {}}

    monkeypatch.setattr(transports, "_request_json", fake_request)
    transports.clear_token_cache()

    async def scenario():
        await channel.send(message, OutboundContent.from_text("收到"))

    asyncio.run(scenario())
    assert calls[-1]["url"].endswith("/im/v1/messages/om_1/reply")
    assert calls[-1]["headers"]["Authorization"] == "Bearer tenant-token"
    assert json.loads(calls[-1]["json"]["content"]) == {"text": "收到"}

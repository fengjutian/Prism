import asyncio
import json

import pytest

from prism_gateway import registry, transports
from prism_gateway.errors import Unauthorized
from prism_gateway.models import OutboundContent


def test_telegram_private_text_round_trip(monkeypatch):
    channel = registry.build(
        "telegram", {"bot_token": "123:test", "webhook_secret": "secret", "allowed_user_ids": "42"}
    )
    headers = {"x-telegram-bot-api-secret-token": "secret"}
    message = {"chat": {"id": 42, "type": "private"}, "from": {"id": 42}, "text": "hello"}
    body = json.dumps({"update_id": 7, "message": message}).encode()
    with pytest.raises(Unauthorized):
        channel.parse_inbound(headers={}, query={}, body=body)
    incoming = channel.parse_inbound(headers=headers, query={}, body=body)
    assert incoming is not None
    assert (incoming.event_id, incoming.external_user_id, incoming.text) == ("7", "42", "hello")
    message.update(chat={"id": 43, "type": "private"}, **{"from": {"id": 43}})
    blocked = json.dumps({"update_id": 8, "message": message}).encode()
    assert channel.parse_inbound(headers=headers, query={}, body=blocked) is None

    async def post(url, payload):
        assert url == "https://api.telegram.org/bot123:test/sendMessage"
        assert payload == {"chat_id": 42, "text": "reply"}
        return {"ok": True}

    monkeypatch.setattr(transports, "post_json", post)
    asyncio.run(channel.send(incoming, OutboundContent.from_text("reply")))

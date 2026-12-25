import asyncio
import json

import pytest

from prism_gateway import registry, transports
from prism_gateway.errors import Unauthorized
from prism_gateway.models import OutboundContent


@pytest.mark.parametrize("is_group", [False, True])
def test_discord_bridge_round_trip(monkeypatch, is_group):
    secret = "s" * 32
    channel = registry.build("discord", {"bot_token": "token", "bridge_secret": secret})
    body = json.dumps(
        {"event_id": "10", "channel_id": "20", "sender_id": "30", "text": "hello", "is_group": is_group}
    ).encode()
    with pytest.raises(Unauthorized):
        channel.parse_inbound(headers={}, query={}, body=body)
    message = channel.parse_inbound(headers={"x-prism-discord-secret": secret}, query={}, body=body)
    assert message.event_id == "10"
    assert message.external_user_id == ("20" if is_group else "30")

    async def post(url, payload, *, headers):
        assert url == "https://discord.com/api/v10/channels/20/messages"
        assert headers == {"Authorization": "Bot token"}
        assert payload == {"content": "@everyone", "allowed_mentions": {"parse": []}}
        return {}

    monkeypatch.setattr(transports, "post_json", post)
    asyncio.run(channel.send(message, OutboundContent.from_text("@everyone")))

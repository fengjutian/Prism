"""Prism endpoint for the Octop Discord Gateway bridge."""

from __future__ import annotations

import hmac
from collections.abc import Mapping
from functools import partial
from importlib import import_module
from typing import ClassVar

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from prism_gateway import transports
from prism_gateway.channel import BaseChannel, ConfigField, clip
from prism_gateway.errors import BadRequest, Unauthorized
from prism_gateway.models import ChannelCapabilities, InboundMessage, OutboundContent, Subject

_load_transports = partial(import_module, "prism_gateway.transports")



class DiscordConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    bot_token: str = Field(max_length=256, pattern=r"^[A-Za-z0-9_.-]+$")
    bridge_secret: str = Field(min_length=32, max_length=256, pattern=r"^[A-Za-z0-9_-]+$")


class BridgeMessage(BaseModel):
    event_id: str = Field(pattern=r"^[0-9]{1,20}$")
    channel_id: str = Field(pattern=r"^[0-9]{1,20}$")
    sender_id: str = Field(pattern=r"^[0-9]{1,20}$")
    text: str = Field(min_length=1, max_length=30000)
    is_group: bool


class DiscordChannel(BaseChannel):
    kind: ClassVar[str] = "discord"
    label: ClassVar[str] = "Discord"
    description: ClassVar[str] = "通过 Octop Gateway 桥接 Discord 文本消息。"
    config_model: ClassVar[type[BaseModel]] = DiscordConfig
    secret_fields: ClassVar[tuple[str, ...]] = ("bot_token", "bridge_secret")
    config_fields: ClassVar[tuple[ConfigField, ...]] = (
        ConfigField("bot_token", "Bot Token", kind="password"),
        ConfigField("bridge_secret", "Bridge Secret", kind="password"),
    )
    capabilities: ClassVar[ChannelCapabilities] = ChannelCapabilities(max_chars=2000)

    def parse_inbound(
        self, *, headers: Mapping[str, str], query: Mapping[str, str], body: bytes
    ) -> InboundMessage:
        received = headers.get("x-prism-discord-secret", "").encode()
        if not hmac.compare_digest(received, self.config["bridge_secret"].encode()):
            raise Unauthorized("Discord 桥接凭据无效")
        try:
            message = BridgeMessage.model_validate_json(body)
        except ValidationError as exc:
            raise BadRequest("Discord 桥接消息格式无效") from exc
        return InboundMessage(
            channel=self.ref,
            event_id=message.event_id,
            subject=Subject(
                external_id=message.channel_id if message.is_group else message.sender_id,
                is_group=message.is_group,
                metadata={"mentioned": True, "sender_id": message.sender_id},
            ),
            text=message.text,
            reply_context={"channel_id": message.channel_id},
        )

    async def send(self, message: InboundMessage, content: OutboundContent) -> None:
        channel_id = message.reply_context["channel_id"]
        await transports.post_json(
            f"https://discord.com/api/v10/channels/{channel_id}/messages",
            {"content": clip(content.text, self.capabilities.max_chars), "allowed_mentions": {"parse": []}},
            headers={"Authorization": f"Bot {self.config['bot_token']}"},
        )

    async def probe(self) -> str:
        _request_json = _load_transports()._request_json

        await _request_json(
            "GET",
            "https://discord.com/api/v10/users/@me",
            headers={"Authorization": f"Bot {self.config['bot_token']}"},
        )
        return "Discord Bot 凭据有效"

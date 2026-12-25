"""Telegram Bot API webhook for private text chats."""

from __future__ import annotations

import hmac
import json
from collections.abc import Mapping
from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict, Field

from prism_gateway import transports
from prism_gateway.channel import BaseChannel, ConfigField, clip, require_text
from prism_gateway.errors import BadRequest, DeliveryError, Unauthorized
from prism_gateway.models import ChannelCapabilities, InboundMessage, OutboundContent, Subject


class TelegramConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    bot_token: str = Field(max_length=256, pattern=r"^[0-9]+:[A-Za-z0-9_-]+$")
    webhook_secret: str = Field(min_length=1, max_length=256, pattern=r"^[A-Za-z0-9_-]+$")
    allowed_user_ids: str = Field(max_length=2000, pattern=r"^[0-9]+(?: *, *[0-9]+)*$")


class TelegramChannel(BaseChannel):
    kind: ClassVar[str] = "telegram"
    label: ClassVar[str] = "Telegram"
    description: ClassVar[str] = "Telegram 私聊机器人，通过 HTTPS Webhook 接收文本消息。"
    config_model: ClassVar[type[BaseModel]] = TelegramConfig
    secret_fields: ClassVar[tuple[str, ...]] = ("bot_token", "webhook_secret")
    config_fields: ClassVar[tuple[ConfigField, ...]] = (
        ConfigField("bot_token", "Bot Token", kind="password"),
        ConfigField(
            "webhook_secret",
            "Webhook Secret",
            kind="password",
            help="与 Telegram setWebhook 的 secret_token 保持一致。",
        ),
        ConfigField("allowed_user_ids", "允许的用户 ID", help="数字用户 ID，多个用英文逗号分隔。"),
    )
    capabilities: ClassVar[ChannelCapabilities] = ChannelCapabilities(max_chars=4096)

    def parse_inbound(
        self, *, headers: Mapping[str, str], query: Mapping[str, str], body: bytes
    ) -> InboundMessage | None:
        received = headers.get("x-telegram-bot-api-secret-token", "").encode()
        if not hmac.compare_digest(received, self.config["webhook_secret"].encode()):
            raise Unauthorized("Telegram Webhook 凭据无效")
        try:
            update = json.loads(body)
        except (UnicodeDecodeError, ValueError) as exc:
            raise BadRequest("Telegram 回调不是合法 JSON") from exc
        if not isinstance(update, dict):
            raise BadRequest("Telegram 回调不是 JSON 对象")
        message = update.get("message")
        if not isinstance(message, dict):
            return None
        chat, sender = message.get("chat"), message.get("from")
        if not isinstance(chat, dict) or chat.get("type") != "private":
            return None
        if not isinstance(sender, dict) or sender.get("is_bot"):
            return None
        chat_id, sender_id, update_id = chat.get("id"), sender.get("id"), update.get("update_id")
        if type(chat_id) is not int or type(sender_id) is not int or type(update_id) is not int:
            raise BadRequest("Telegram 回调缺少有效标识")
        if chat_id != sender_id or not self._allows(str(sender_id)):
            return None
        raw_text = message.get("text")
        if not isinstance(raw_text, str) or not raw_text.strip():
            return None
        return InboundMessage(
            channel=self.ref,
            event_id=str(update_id),
            subject=Subject(external_id=str(sender_id)),
            text=require_text(raw_text),
            reply_context={"chat_id": chat_id},
        )

    async def _call(self, method: str, payload: dict[str, Any]) -> None:
        url = f"https://api.telegram.org/bot{self.config['bot_token']}/{method}"
        response = await transports.post_json(url, payload)
        if response.get("ok") is not True:
            raise DeliveryError("Telegram Bot API 请求失败")

    async def send(self, message: InboundMessage, content: OutboundContent) -> None:
        await self._send_text(message.reply_context["chat_id"], content)

    async def push(self, external_user_id: str, content: OutboundContent) -> None:
        if not self._allows(external_user_id):
            raise DeliveryError("Telegram 用户未获授权")
        await self._send_text(int(external_user_id), content)

    async def _send_text(self, chat_id: int, content: OutboundContent) -> None:
        await self._call(
            "sendMessage", {"chat_id": chat_id, "text": clip(content.text, self.capabilities.max_chars)}
        )

    def _allows(self, user_id: str) -> bool:
        return user_id in self.config["allowed_user_ids"].replace(" ", "").split(",")

    async def probe(self) -> str:
        await self._call("getMe", {})
        return "Telegram Bot 连接成功"

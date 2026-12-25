"""飞书（Lark）事件订阅适配器。

接入方式：飞书开放平台 → 事件与回调 → 请求地址。平台回调有两种：

1. `url_verification`：POST 一段 JSON，要求原样返回 `{"challenge": "..."}`；
2. `im.message.receive_v1`：文本消息事件，回复走 `im/v1/messages/{id}/reply`。

签名：`X-Lark-Signature = sha256(timestamp + nonce + encrypt_key + body)`；
配置 Encrypt Key 后请求体整体是 `{"encrypt": "..."}`，AES-256-CBC 解密。
没有 Encrypt Key 时按明文处理，只校验可选的 Verification Token。

群聊默认只有被 @ 才处理：适配器把 `is_group` 与 `mentioned` 放进 Subject，
由宿主按 `channel_group_activation` 决定是否丢弃。
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from typing import Any, ClassVar
from urllib.parse import quote

from pydantic import BaseModel, ConfigDict, Field

from prism_gateway import transports
from prism_gateway.channel import BaseChannel, ConfigField, clip, require_text
from prism_gateway.channels import feishu_crypto
from prism_gateway.errors import BadRequest, Forbidden, Unauthorized
from prism_gateway.models import (
    ChannelCapabilities,
    ChannelRef,
    ContentPart,
    DownloadedMedia,
    GatewayResponse,
    InboundMessage,
    OutboundContent,
    Subject,
    unsupported_part_kind,
)

_API_BASE = "https://open.feishu.cn/open-apis"
_TOKEN_URL = f"{_API_BASE}/auth/v3/tenant_access_token/internal"
_SEND_URL = f"{_API_BASE}/im/v1/messages"
_REPLY_URL = f"{_API_BASE}/im/v1/messages/{{message_id}}/reply"
_MENTION = re.compile(r"@_user_\d+")


class FeishuConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    app_id: str = Field(min_length=1, max_length=200)
    app_secret: str = Field(min_length=1, max_length=500)
    encrypt_key: str = Field(default="", max_length=200)
    verification_token: str = Field(default="", max_length=200)
    # 可选：机器人自己的 open_id。配了才精确判断“@ 的是不是机器人”，
    # 不配时群聊里出现任意 mention 都视为被触发（宁可多回，不漏回）。
    bot_open_id: str = Field(default="", max_length=120)


def _header(headers: Mapping[str, str], name: str) -> str:
    return headers.get(name) or headers.get(name.lower()) or ""


def _event_id(header: Mapping[str, Any], message: Mapping[str, Any], body: bytes) -> str:
    for value in (header.get("event_id"), message.get("message_id")):
        if value:
            return str(value)[:200]
    return "sha256:" + hashlib.sha256(body).hexdigest()[:120]


class FeishuChannel(BaseChannel):
    kind: ClassVar[str] = "feishu"
    label: ClassVar[str] = "飞书"
    description: ClassVar[str] = "飞书自建应用：单聊与群聊 @ 消息，回复走消息回复接口。"
    config_model: ClassVar[type[BaseModel]] = FeishuConfig
    secret_fields: ClassVar[tuple[str, ...]] = (
        "app_secret",
        "encrypt_key",
        "verification_token",
    )
    config_fields: ClassVar[tuple[ConfigField, ...]] = (
        ConfigField(name="app_id", label="App ID", placeholder="cli_xxxxxxxx"),
        ConfigField(
            name="app_secret",
            label="App Secret",
            kind="password",
            help="飞书开放平台 → 凭证与基础信息。",
        ),
        ConfigField(
            name="encrypt_key",
            label="Encrypt Key",
            kind="password",
            required=False,
            help="事件订阅的加密密钥；留空按明文处理。",
        ),
        ConfigField(
            name="verification_token",
            label="Verification Token",
            kind="password",
            required=False,
            help="事件订阅的校验 Token；留空不校验。",
        ),
        ConfigField(
            name="bot_open_id",
            label="机器人 Open ID",
            required=False,
            help="可选；群聊里精确判断 @ 的是不是机器人。",
        ),
    )
    capabilities: ClassVar[ChannelCapabilities] = ChannelCapabilities(max_chars=4000)

    def __init__(self, ref: ChannelRef, config: Mapping[str, Any]) -> None:
        super().__init__(ref, config)

    # ---- 回调 ---------------------------------------------------------

    def _payload(self, headers: Mapping[str, str], body: bytes) -> dict[str, Any]:
        encrypt_key = str(self.config.get("encrypt_key") or "")
        if encrypt_key:
            timestamp = _header(headers, "X-Lark-Request-Timestamp")
            nonce = _header(headers, "X-Lark-Request-Nonce")
            received = _header(headers, "X-Lark-Signature")
            if not (timestamp and nonce and received):
                raise Unauthorized("缺少飞书签名头")
            if not feishu_crypto.verify_signature(encrypt_key, timestamp, nonce, body, received):
                raise Forbidden("飞书签名校验失败")
        try:
            payload = feishu_crypto.decode_event(body, encrypt_key)
        except feishu_crypto.FeishuCryptoError as exc:
            raise BadRequest(str(exc)) from exc
        token = str(self.config.get("verification_token") or "")
        if token and payload.get("token") != token:
            # 飞书 v2 事件把 token 放在 header 里。
            header = payload.get("header")
            if not isinstance(header, dict) or header.get("token") != token:
                raise Forbidden("飞书 Verification Token 不匹配")
        return payload

    def verify_callback(
        self,
        *,
        headers: Mapping[str, str],
        body: bytes,
    ) -> GatewayResponse | None:
        payload = self._payload(headers, body)
        if payload.get("type") != "url_verification":
            return None
        challenge = str(payload.get("challenge") or "")
        if not challenge:
            raise BadRequest("飞书 URL 验证缺少 challenge")
        return GatewayResponse(
            body=json.dumps({"challenge": challenge}, ensure_ascii=False),
            media_type="application/json",
        )

    def parse_inbound(
        self,
        *,
        headers: Mapping[str, str],
        query: Mapping[str, str],
        body: bytes,
    ) -> InboundMessage | None:
        payload = self._payload(headers, body)
        if payload.get("type") == "url_verification":
            return None

        header = payload.get("header")
        event = payload.get("event")
        if not isinstance(header, dict) or not isinstance(event, dict):
            return None
        if header.get("event_type") != "im.message.receive_v1":
            return None

        message = event.get("message")
        sender = event.get("sender")
        if not isinstance(message, dict) or not isinstance(sender, dict):
            raise BadRequest("飞书事件缺少 message/sender", status_code=422)
        sender_id = sender.get("sender_id")
        external_user_id = ""
        if isinstance(sender_id, dict):
            external_user_id = str(
                sender_id.get("open_id") or sender_id.get("user_id") or sender_id.get("union_id") or ""
            ).strip()
        if not external_user_id:
            raise BadRequest("飞书事件缺少发送人", status_code=422)

        chat_type = str(message.get("chat_type") or "")
        is_group = chat_type == "group"
        mentions = message.get("mentions")
        mentioned = self._mentioned(mentions if isinstance(mentions, list) else [])
        reply_context = {
            "chat_id": str(message.get("chat_id") or ""),
            "message_id": str(message.get("message_id") or ""),
            "chat_type": chat_type,
        }
        subject = Subject(
            external_id=external_user_id[:120],
            is_group=is_group,
            metadata={"feishu_open_id": external_user_id, "mentioned": mentioned},
        )

        message_type = str(message.get("message_type") or "")
        if message_type == "image":
            image_key = ""
            if isinstance(message.get("content"), str):
                try:
                    parsed_image = json.loads(message["content"])
                except ValueError:
                    parsed_image = {}
                if isinstance(parsed_image, dict):
                    image_key = str(parsed_image.get("image_key") or "")
            if image_key:
                return InboundMessage(
                    channel=self.ref,
                    event_id=_event_id(header, message, body),
                    subject=subject,
                    text="",
                    parts=(ContentPart(kind="image", ref=image_key, media_type="image/png"),),
                    # 下载失败/媒体开关关闭时，宿主仍可按这个降级回复。
                    unsupported_parts=("image",),
                    reply_context=reply_context,
                )
        if message_type != "text":
            return InboundMessage(
                channel=self.ref,
                event_id=_event_id(header, message, body),
                subject=subject,
                text="",
                parts=(),
                unsupported_parts=(unsupported_part_kind(message_type),),
                reply_context=reply_context,
            )

        content = message.get("content")
        text = ""
        if isinstance(content, str):
            try:
                parsed = json.loads(content)
            except ValueError:
                parsed = {}
            if isinstance(parsed, dict):
                text = str(parsed.get("text") or "")
        text = _MENTION.sub("", text).strip()
        if not text:
            return None
        return InboundMessage(
            channel=self.ref,
            event_id=_event_id(header, message, body),
            subject=subject,
            text=require_text(text),
            parts=(ContentPart(kind="text", text=text),),
            reply_context=reply_context,
        )

    def _mentioned(self, mentions: list[Any]) -> bool:
        if not mentions:
            return False
        bot_open_id = str(self.config.get("bot_open_id") or "")
        if not bot_open_id:
            return True
        for item in mentions:
            if not isinstance(item, dict):
                continue
            identity = item.get("id")
            if isinstance(identity, dict) and identity.get("open_id") == bot_open_id:
                return True
        return False

    # ---- 出站 ---------------------------------------------------------

    async def _token(self) -> str:
        return await transports.access_token(
            f"feishu:{self.config['app_id']}",
            _TOKEN_URL,
            json_body={
                "app_id": self.config["app_id"],
                "app_secret": self.config["app_secret"],
            },
            token_field="tenant_access_token",
            expires_field="expire",
            operation="飞书获取 tenant_access_token",
        )

    async def download_media(self, part: ContentPart) -> DownloadedMedia | None:
        """飞书图片：`image_key` → `/im/v1/images/{key}?type=message`。"""
        if part.kind != "image" or not part.ref:
            return None
        token = await self._token()
        data, content_type = await transports.get_bytes(
            f"{_API_BASE}/im/v1/images/{quote(part.ref)}",
            params={"type": "message"},
            headers={"Authorization": f"Bearer {token}"},
        )
        media_type = content_type if content_type.startswith("image/") else "image/png"
        suffix = {"image/jpeg": ".jpg", "image/webp": ".webp"}.get(media_type, ".png")
        return DownloadedMedia(data=data, filename=f"{part.ref}{suffix}", media_type=media_type)

    async def send(self, message: InboundMessage, content: OutboundContent) -> None:
        token = await self._token()
        message_id = str(message.reply_context.get("message_id") or "")
        payload = {
            "msg_type": "text",
            "content": json.dumps({"text": clip(content.text, self.capabilities.max_chars)}, ensure_ascii=False),
        }
        headers = {"Authorization": f"Bearer {token}"}
        if message_id:
            await transports.send_text(
                _REPLY_URL.format(message_id=quote(message_id)),
                payload,
                headers=headers,
                operation="飞书回复",
            )
            return
        await self.push(message.external_user_id, content)

    async def push(self, external_user_id: str, content: OutboundContent) -> None:
        token = await self._token()
        await transports.send_text(
            _SEND_URL,
            {
                "receive_id": external_user_id,
                "msg_type": "text",
                "content": json.dumps(
                    {"text": clip(content.text, self.capabilities.max_chars)}, ensure_ascii=False
                ),
            },
            params={"receive_id_type": "open_id"},
            headers={"Authorization": f"Bearer {token}"},
            operation="飞书主动推送",
        )

    async def probe(self) -> str:
        transports.invalidate(f"feishu:{self.config['app_id']}")
        await self._token()
        return "飞书 tenant_access_token 获取成功"

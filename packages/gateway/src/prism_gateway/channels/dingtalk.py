"""钉钉（企业内部机器人 / HTTP 回调）。

接入方式：钉钉开放平台「机器人」配置 HTTP 回调地址。平台每次推送消息时带
`timestamp` 与 `sign` 两个请求头：

    sign = Base64(HMAC-SHA256(timestamp + "\\n" + AppSecret, AppSecret))

验签通过后从事件里取文本与 `senderStaffId`。回复不走应用的 access_token，
而是用事件自带的 `sessionWebhook`（1.5 小时有效、只对本次会话有效），
少一次 token 交换，也少一份需要保管的凭据。

不支持：Stream 模式（需要长连接）、加密事件（`encrypt` 字段）。
图片/文件等非文本消息不静默丢弃，而是以 `unsupported_parts` 透出。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from collections.abc import Mapping
from typing import Any, ClassVar
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field

from prism_gateway import transports
from prism_gateway.channel import BaseChannel, ConfigField, clip, require_text
from prism_gateway.errors import BadRequest, DeliveryError, Unauthorized
from prism_gateway.models import (
    ChannelCapabilities,
    ChannelRef,
    ContentPart,
    DownloadedMedia,
    InboundMessage,
    OutboundContent,
    Subject,
    unsupported_part_kind,
)

_MAX_CLOCK_SKEW_SECONDS = 3600
_TOKEN_URL = "https://api.dingtalk.com/v1.0/oauth2/accessToken"
_PUSH_URL = "https://api.dingtalk.com/v1.0/robot/oToMessages/batchSend"
_FILE_URL = "https://api.dingtalk.com/v1.0/robot/messageFiles/download"


class DingTalkConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    client_id: str = Field(min_length=1, max_length=200)
    client_secret: str = Field(min_length=1, max_length=500)


def _timestamp_seconds(raw: str) -> int:
    value = int(float(raw))
    # 钉钉历史上同时出现秒与毫秒时间戳。
    return value // 1000 if value > 10**12 else value


def _expected_sign(timestamp: str, app_secret: str) -> str:
    digest = hmac.new(
        app_secret.encode("utf-8"),
        f"{timestamp}\n{app_secret}".encode(),
        hashlib.sha256,
    ).digest()
    return base64.b64encode(digest).decode()


def _event_id(payload: dict[str, Any], body: bytes) -> str:
    for key in ("msgId", "MsgId"):
        value = payload.get(key)
        if value:
            return str(value)[:200]
    # 没有消息 id 时用正文哈希兜底：平台重试同一份正文仍然会被去重。
    return "sha256:" + hashlib.sha256(body).hexdigest()[:120]


class DingTalkChannel(BaseChannel):
    kind: ClassVar[str] = "dingtalk"
    label: ClassVar[str] = "钉钉"
    description: ClassVar[str] = "钉钉企业内部机器人：单聊与群聊 @ 消息，回复走会话 Webhook。"
    config_model: ClassVar[type[BaseModel]] = DingTalkConfig
    secret_fields: ClassVar[tuple[str, ...]] = ("client_secret",)
    config_fields: ClassVar[tuple[ConfigField, ...]] = (
        ConfigField(
            name="client_id",
            label="AppKey / Client ID",
            placeholder="dingxxxxxxxx",
            help="钉钉开放平台 → 应用 → 凭证与基础信息。",
        ),
        ConfigField(
            name="client_secret",
            label="AppSecret",
            kind="password",
            help="只写不读；更新时留空表示保持原值。",
        ),
    )
    capabilities: ClassVar[ChannelCapabilities] = ChannelCapabilities(max_chars=4000)

    def __init__(self, ref: ChannelRef, config: Mapping[str, Any]) -> None:
        super().__init__(ref, config)

    def parse_inbound(
        self,
        *,
        headers: Mapping[str, str],
        query: Mapping[str, str],
        body: bytes,
    ) -> InboundMessage | None:
        timestamp = headers.get("timestamp") or ""
        received = headers.get("sign") or ""
        if not timestamp or not received:
            raise Unauthorized("缺少钉钉签名头")
        try:
            ts = float(timestamp)
            if not ts:
                raise ValueError("empty timestamp")
            if abs(time.time() - _timestamp_seconds(timestamp)) > _MAX_CLOCK_SKEW_SECONDS:
                raise ValueError("timestamp out of range")
        except (TypeError, ValueError, OverflowError) as exc:
            raise Unauthorized("钉钉签名时间戳非法或已过期") from exc

        expected = _expected_sign(timestamp, self.config["client_secret"])
        if not hmac.compare_digest(expected, received):
            raise Unauthorized("钉钉签名校验失败")

        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise BadRequest("钉钉回调不是合法 JSON") from exc
        if not isinstance(payload, dict):
            raise BadRequest("钉钉回调不是 JSON 对象")
        if payload.get("encrypt"):
            raise BadRequest("暂不支持钉钉加密事件（encrypt 字段）")
        msg_type = str(payload.get("msgtype") or "").strip()
        if msg_type == "event":
            return None

        external_user_id = str(
            payload.get("senderStaffId") or payload.get("senderId") or payload.get("senderNick") or ""
        ).strip()
        if not external_user_id:
            raise BadRequest("钉钉事件缺少发送人标识", status_code=422)
        conversation_type = str(payload.get("conversationType") or "")
        is_group = conversation_type == "2"
        subject = Subject(
            external_id=external_user_id[:120],
            is_group=is_group,
            metadata={"staff_id": external_user_id, "mentioned": True},
        )
        reply_context = {
            "session_webhook": str(payload.get("sessionWebhook") or ""),
            "conversation_id": str(payload.get("conversationId") or ""),
            "conversation_type": conversation_type,
            "sender_staff_id": external_user_id,
        }

        if msg_type == "picture":
            picture = payload.get("picture")
            download_code = ""
            if isinstance(picture, dict):
                download_code = str(picture.get("downloadCode") or "")
            download_code = download_code or str(payload.get("downloadCode") or "")
            if download_code:
                return InboundMessage(
                    channel=self.ref,
                    event_id=_event_id(payload, body),
                    subject=subject,
                    text="",
                    parts=(ContentPart(kind="image", ref=download_code, media_type="image/jpeg"),),
                    unsupported_parts=("image",),
                    reply_context=reply_context,
                )

        if msg_type != "text":
            # 图片/文件等先不猜内容，明确告诉宿主「这条里有处理不了的部分」，
            # 而不是静默丢弃。真正的下载与解析在 P1 之后单独接。
            return InboundMessage(
                channel=self.ref,
                event_id=_event_id(payload, body),
                subject=subject,
                text="",
                parts=(),
                unsupported_parts=(unsupported_part_kind(msg_type),),
                reply_context=reply_context,
            )

        text_value = (payload.get("text") or {}).get("content") if isinstance(payload.get("text"), dict) else None
        text = str(text_value or "").strip()
        if not text:
            return None

        return InboundMessage(
            channel=self.ref,
            event_id=_event_id(payload, body),
            subject=subject,
            text=require_text(text),
            parts=(ContentPart(kind="text", text=text),),
            reply_context=reply_context,
        )

    async def download_media(self, part: ContentPart) -> DownloadedMedia | None:
        """钉钉图片：downloadCode → 临时 downloadUrl → 字节。"""
        if part.kind != "image" or not part.ref:
            return None
        token = await self._access_token(operation="钉钉下载图片")
        data = await transports.post_json(
            _FILE_URL,
            {"downloadCode": part.ref, "robotCode": self.config["client_id"]},
            headers={"x-acs-dingtalk-access-token": token},
            operation="钉钉下载图片",
        )
        url = str(data.get("downloadUrl") or "")
        parsed = urlparse(url)
        # 只允许钉钉/阿里云域名，避免被伪造响应引到任意地址。
        host = (parsed.hostname or "").lower()
        if parsed.scheme != "https" or not (host.endswith("dingtalk.com") or host.endswith("aliyuncs.com")):
            raise DeliveryError("钉钉下载地址不在允许域名内")
        raw, content_type = await transports.get_bytes(url)
        media_type = content_type if content_type.startswith("image/") else "image/jpeg"
        return DownloadedMedia(data=raw, filename=f"{part.ref}.jpg", media_type=media_type)

    async def send(self, message: InboundMessage, content: OutboundContent) -> None:
        url = str(message.reply_context.get("session_webhook") or "")
        parsed = urlparse(url)
        # sessionWebhook 只应指向钉钉；限定域名避免把回复发到任意地址。
        if parsed.scheme != "https" or not (parsed.hostname or "").endswith("dingtalk.com"):
            raise DeliveryError("钉钉事件缺少合法的 sessionWebhook")
        await transports.send_text(
            url,
            {"msgtype": "text", "text": {"content": clip(content.text, self.capabilities.max_chars)}},
            operation="钉钉回复",
        )

    async def probe(self) -> str:
        """用 AppKey/AppSecret 换一次 access_token，验证凭据是否还有效。"""
        # 强制绕过缓存：轮换了 AppSecret 之后，旧 token 可能还没过期。
        transports.invalidate(f"dingtalk:{self.config['client_id']}")
        await self._access_token(operation="钉钉连接检查")
        return "钉钉 access_token 获取成功"

    async def _access_token(self, *, operation: str = "钉钉获取 access_token") -> str:
        return await transports.access_token(
            f"dingtalk:{self.config['client_id']}",
            _TOKEN_URL,
            json_body={
                "appKey": self.config["client_id"],
                "appSecret": self.config["client_secret"],
            },
            token_field="accessToken",
            expires_field="expireIn",
            operation=operation,
        )

    async def push(self, external_user_id: str, content: OutboundContent) -> None:
        """单聊主动消息：走机器人 oToMessages，不依赖事件的 sessionWebhook。"""
        token = await self._access_token()
        await transports.send_text(
            _PUSH_URL,
            {
                "robotCode": self.config["client_id"],
                "userIds": [external_user_id],
                "msgKey": "sampleText",
                "msgParam": json.dumps(
                    {"content": clip(content.text, self.capabilities.max_chars)},
                    ensure_ascii=False,
                ),
            },
            headers={"x-acs-dingtalk-access-token": token},
            operation="钉钉主动推送",
        )

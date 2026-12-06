"""企业微信（自建应用回调）。

接入方式：企业微信管理后台 → 应用 → 接收消息 → 设置 API 接收。
URL 验证与消息回调都走同一套 `msg_signature` + AES 解密：

    msg_signature = sha1(sort(token, timestamp, nonce, Encrypt))

收到回调后立即 200，再由后台任务用 `access_token` 调
`cgi-bin/message/send` 主动回复——企业微信只等 5 秒，同步跑 Agent 会超时。

不支持：智能机器人（aibot）回调、群机器人（只支持出站）。
图片/语音等非文本消息以 `unsupported_parts` 透出，不静默丢弃。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, ClassVar

from defusedxml import ElementTree
from pydantic import BaseModel, ConfigDict, Field

from prism_gateway import signing, transports
from prism_gateway.channel import BaseChannel, ConfigField, clip_bytes, require_text
from prism_gateway.errors import BadRequest, DeliveryError, Forbidden, Unauthorized
from prism_gateway.models import (
    ChannelCapabilities,
    ChannelRef,
    ContentPart,
    DownloadedMedia,
    InboundMessage,
    OutboundContent,
    Subject,
    VerificationChallenge,
    unsupported_part_kind,
)

_API_BASE = "https://qyapi.weixin.qq.com"
_TOKEN_URL = f"{_API_BASE}/cgi-bin/gettoken"
_SEND_URL = f"{_API_BASE}/cgi-bin/message/send"


class WeComConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    corp_id: str = Field(min_length=1, max_length=200)
    corp_secret: str = Field(min_length=1, max_length=500)
    agent_id: int = Field(gt=0)
    token: str = Field(min_length=1, max_length=200)
    encoding_aes_key: str = Field(min_length=43, max_length=43)


def _parse_xml(raw: str) -> dict[str, str]:
    try:
        root = ElementTree.fromstring(raw)
    except Exception as exc:  # noqa: BLE001 - defusedxml 的异常类型不止一种
        raise BadRequest("企业微信回调不是合法 XML") from exc
    return {child.tag: (child.text or "") for child in root}


def _require_param(query: Mapping[str, str], name: str) -> str:
    value = query.get(name) or ""
    if not value:
        raise Unauthorized(f"企业微信回调缺少 {name}")
    return value


class WeComChannel(BaseChannel):
    kind: ClassVar[str] = "wecom"
    label: ClassVar[str] = "企业微信"
    description: ClassVar[str] = "企业微信自建应用：单聊与群聊文本消息，回复走应用消息接口。"
    config_model: ClassVar[type[BaseModel]] = WeComConfig
    secret_fields: ClassVar[tuple[str, ...]] = ("corp_secret", "token", "encoding_aes_key")
    config_fields: ClassVar[tuple[ConfigField, ...]] = (
        ConfigField(name="corp_id", label="企业 ID (CorpID)", placeholder="wwxxxxxxxx"),
        ConfigField(
            name="corp_secret",
            label="应用 Secret",
            kind="password",
            help="企业微信 → 应用 → 开发者接口 → Secret。",
        ),
        ConfigField(name="agent_id", label="应用 AgentID", placeholder="1000002"),
        ConfigField(
            name="token",
            label="回调 Token",
            kind="password",
            help="接收消息服务器配置里的 Token，用于验签。",
        ),
        ConfigField(
            name="encoding_aes_key",
            label="EncodingAESKey",
            kind="password",
            help="43 位；用于回调消息解密。",
        ),
    )
    # 企业微信的正文上限是 2048 字节（不是字符），两个口径都给。
    capabilities: ClassVar[ChannelCapabilities] = ChannelCapabilities(max_chars=2048, max_bytes=2048)

    def __init__(self, ref: ChannelRef, config: Mapping[str, Any]) -> None:
        super().__init__(ref, config)

    def verify(
        self,
        *,
        query: Mapping[str, str],
        headers: Mapping[str, str] | None = None,
    ) -> VerificationChallenge | None:
        encrypted = _require_param(query, "echostr")
        timestamp = _require_param(query, "timestamp")
        nonce = _require_param(query, "nonce")
        received = _require_param(query, "msg_signature")
        if not signing.verify_signature(self.config["token"], timestamp, nonce, encrypted, received):
            raise Forbidden("企业微信签名校验失败")
        try:
            plain = signing.decrypt(encrypted, self.config["encoding_aes_key"], self.config["corp_id"])
        except signing.CryptoError as exc:
            raise BadRequest("企业微信 echostr 解密失败") from exc
        return VerificationChallenge(body=plain)

    def parse_inbound(
        self,
        *,
        headers: Mapping[str, str],
        query: Mapping[str, str],
        body: bytes,
    ) -> InboundMessage | None:
        timestamp = _require_param(query, "timestamp")
        nonce = _require_param(query, "nonce")
        received = _require_param(query, "msg_signature")
        try:
            outer = _parse_xml(body.decode("utf-8"))
        except UnicodeDecodeError as exc:
            raise BadRequest("企业微信回调不是 UTF-8") from exc
        encrypted = outer.get("Encrypt") or ""
        if not encrypted:
            raise BadRequest("企业微信回调缺少 Encrypt")
        if not signing.verify_signature(self.config["token"], timestamp, nonce, encrypted, received):
            raise Forbidden("企业微信签名校验失败")
        try:
            plain = signing.decrypt(encrypted, self.config["encoding_aes_key"], self.config["corp_id"])
        except signing.CryptoError as exc:
            raise BadRequest("企业微信消息解密失败") from exc

        fields = _parse_xml(plain)
        msg_type = str(fields.get("MsgType") or "").strip()
        if msg_type == "event":
            return None

        external_user_id = str(fields.get("FromUserName") or "").strip()
        if not external_user_id:
            raise BadRequest("企业微信消息缺少发送人", status_code=422)
        event_id = str(fields.get("MsgId") or "").strip()
        if not event_id:
            event_id = "sha1:" + signing.signature("", "", "", encrypted)
        reply_context = {"agent_id": int(self.config["agent_id"])}

        if msg_type == "image":
            media_id = str(fields.get("MediaId") or "").strip()
            if media_id:
                return InboundMessage(
                    channel=self.ref,
                    event_id=event_id[:200],
                    subject=Subject(external_id=external_user_id[:120]),
                    text="",
                    parts=(ContentPart(kind="image", ref=media_id, media_type="image/jpeg"),),
                    unsupported_parts=("image",),
                    reply_context=reply_context,
                )

        if msg_type != "text":
            return InboundMessage(
                channel=self.ref,
                event_id=event_id[:200],
                subject=Subject(external_id=external_user_id[:120]),
                text="",
                parts=(),
                unsupported_parts=(unsupported_part_kind(msg_type),),
                reply_context=reply_context,
            )

        text = str(fields.get("Content") or "").strip()
        if not text:
            return None
        return InboundMessage(
            channel=self.ref,
            event_id=event_id[:200],
            subject=Subject(external_id=external_user_id[:120]),
            text=require_text(text),
            parts=(ContentPart(kind="text", text=text),),
            reply_context=reply_context,
        )

    async def download_media(self, part: ContentPart) -> DownloadedMedia | None:
        """企业微信图片：`MediaId` → `cgi-bin/media/get`。"""
        if part.kind != "image" or not part.ref:
            return None
        token = await self._token(f"wecom:{self.config['corp_id']}")
        data, content_type = await transports.get_bytes(
            f"{_API_BASE}/cgi-bin/media/get",
            params={"access_token": token, "media_id": part.ref},
        )
        media_type = content_type if content_type.startswith("image/") else "image/jpeg"
        return DownloadedMedia(data=data, filename=f"{part.ref}.jpg", media_type=media_type)

    async def send(self, message: InboundMessage, content: OutboundContent) -> None:
        cache_key = f"wecom:{self.config['corp_id']}"
        token = await self._token(cache_key)
        payload = {
            "touser": message.subject.external_id,
            "msgtype": "text",
            "agentid": int(self.config["agent_id"]),
            "text": {"content": clip_bytes(content.text, self.capabilities.max_bytes)},
        }
        try:
            await self._post(token, payload)
        except DeliveryError as exc:
            if not transports.is_token_error(exc.code):
                raise
            transports.invalidate(cache_key)
            token = await self._token(cache_key)
            await self._post(token, payload)

    async def probe(self) -> str:
        """强制重新取一次 token，验证 CorpID / Secret 仍然有效。"""
        transports.invalidate(f"wecom:{self.config['corp_id']}")
        await self._token(f"wecom:{self.config['corp_id']}", operation="企业微信连接检查")
        return "企业微信 access_token 获取成功"

    async def push(self, external_user_id: str, content: OutboundContent) -> None:
        """主动消息与应用回复走同一个接口，只是没有入站事件。"""
        fake = InboundMessage(
            channel=self.ref,
            event_id="push",
            subject=Subject(external_id=external_user_id),
            text=content.text,
            reply_context={"agent_id": int(self.config["agent_id"])},
        )
        await self.send(fake, content)

    async def _token(self, cache_key: str, *, operation: str = "企业微信获取 access_token") -> str:
        return await transports.access_token(
            cache_key,
            _TOKEN_URL,
            params={
                "corpid": self.config["corp_id"],
                "corpsecret": self.config["corp_secret"],
            },
            operation=operation,
        )

    async def _post(self, token: str, payload: dict[str, Any]) -> None:
        await transports.send_text(
            _SEND_URL,
            payload,
            params={"access_token": token},
            operation="企业微信发送回复",
        )

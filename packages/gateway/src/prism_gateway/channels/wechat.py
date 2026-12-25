"""微信公众号（服务号 / 订阅号）消息回调。

支持两种模式：

- 明文模式：`signature = sha1(sort(token, timestamp, nonce))`；
- 安全模式：XML 里带 `<Encrypt>`，用 `msg_signature` + EncodingAESKey 解密，
  `receive_id` 是公众号 `app_id`。

和企微一样，回调先 200，再用 access_token 调客服消息接口主动回复。
未配置 EncodingAESKey 时按明文模式处理；配置了也仍兼容明文请求。

不支持：模板消息、网页授权、个人微信（没有官方协议）。
图片/语音等非文本消息以 `unsupported_parts` 透出，不静默丢弃。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, ClassVar

from defusedxml import ElementTree
from pydantic import BaseModel, ConfigDict, Field, field_validator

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

_API_BASE = "https://api.weixin.qq.com"
_TOKEN_URL = f"{_API_BASE}/cgi-bin/token"
_SEND_URL = f"{_API_BASE}/cgi-bin/message/custom/send"


class WeChatConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    app_id: str = Field(min_length=1, max_length=200)
    app_secret: str = Field(min_length=1, max_length=500)
    token: str = Field(min_length=1, max_length=200)
    # 为空表示只接收明文模式；安全模式必须配 43 位 EncodingAESKey。
    encoding_aes_key: str = ""

    @field_validator("encoding_aes_key")
    @classmethod
    def _check_aes_key(cls, value: str) -> str:
        if value and len(value) != 43:
            raise ValueError("EncodingAESKey 必须是 43 位")
        return value


def _parse_xml(raw: str) -> dict[str, str]:
    try:
        root = ElementTree.fromstring(raw)
    except Exception as exc:  # noqa: BLE001
        raise BadRequest("微信回调不是合法 XML") from exc
    return {child.tag: (child.text or "") for child in root}


def _require_param(query: Mapping[str, str], name: str) -> str:
    value = query.get(name) or ""
    if not value:
        raise Unauthorized(f"微信回调缺少 {name}")
    return value


class WeChatChannel(BaseChannel):
    kind: ClassVar[str] = "wechat"
    label: ClassVar[str] = "微信公众号"
    description: ClassVar[str] = "微信公众号文本消息：明文或安全模式回调，回复走客服消息接口。"
    config_model: ClassVar[type[BaseModel]] = WeChatConfig
    secret_fields: ClassVar[tuple[str, ...]] = ("app_secret", "token", "encoding_aes_key")
    config_fields: ClassVar[tuple[ConfigField, ...]] = (
        ConfigField(name="app_id", label="AppID", placeholder="wxxxxxxxxxxxxxxxxx"),
        ConfigField(
            name="app_secret",
            label="AppSecret",
            kind="password",
            help="公众号后台 → 开发 → 基本配置。",
        ),
        ConfigField(
            name="token",
            label="服务器配置 Token",
            kind="password",
            help="与公众号后台「服务器配置」里的 Token 一致。",
        ),
        ConfigField(
            name="encoding_aes_key",
            label="EncodingAESKey（可选）",
            kind="password",
            required=False,
            help="安全模式填 43 位；留空表示只接明文模式。",
        ),
    )
    # 客服消息接口的 text.content 上限是 2048 字节。
    capabilities: ClassVar[ChannelCapabilities] = ChannelCapabilities(max_chars=2048, max_bytes=2048)

    def __init__(self, ref: ChannelRef, config: Mapping[str, Any]) -> None:
        super().__init__(ref, config)

    def verify(
        self,
        *,
        query: Mapping[str, str],
        headers: Mapping[str, str] | None = None,
    ) -> VerificationChallenge | None:
        timestamp = _require_param(query, "timestamp")
        nonce = _require_param(query, "nonce")
        received = _require_param(query, "signature")
        expected = signing.signature(self.config["token"], timestamp, nonce)
        if expected != received:
            raise Forbidden("微信签名校验失败")
        return VerificationChallenge(body=query.get("echostr") or "")

    def parse_inbound(
        self,
        *,
        headers: Mapping[str, str],
        query: Mapping[str, str],
        body: bytes,
    ) -> InboundMessage | None:
        timestamp = _require_param(query, "timestamp")
        nonce = _require_param(query, "nonce")
        try:
            outer = _parse_xml(body.decode("utf-8"))
        except UnicodeDecodeError as exc:
            raise BadRequest("微信回调不是 UTF-8") from exc

        encrypted = outer.get("Encrypt") or ""
        if encrypted:
            aes_key = self.config.get("encoding_aes_key") or ""
            if not aes_key:
                raise BadRequest("收到安全模式消息但未配置 EncodingAESKey")
            received = query.get("msg_signature") or ""
            if not signing.verify_signature(self.config["token"], timestamp, nonce, encrypted, received):
                raise Forbidden("微信签名校验失败")
            try:
                plain = signing.decrypt(encrypted, aes_key, self.config["app_id"])
            except signing.CryptoError as exc:
                raise BadRequest("微信消息解密失败") from exc
            fields = _parse_xml(plain)
        else:
            received = query.get("signature") or ""
            expected = signing.signature(self.config["token"], timestamp, nonce)
            if not received or expected != received:
                raise Forbidden("微信签名校验失败")
            fields = outer

        msg_type = str(fields.get("MsgType") or "").strip()
        if msg_type == "event":
            return None

        external_user_id = str(fields.get("FromUserName") or "").strip()
        if not external_user_id:
            raise BadRequest("微信消息缺少发送人", status_code=422)
        event_id = str(fields.get("MsgId") or "").strip()
        if not event_id:
            event_id = "sha1:" + signing.signature("", "", "", encrypted or body.hex())
        reply_context = {"open_id": external_user_id}

        if msg_type == "image":
            reference = str(fields.get("PicUrl") or fields.get("MediaId") or "").strip()
            if reference:
                return InboundMessage(
                    channel=self.ref,
                    event_id=event_id[:200],
                    subject=Subject(external_id=external_user_id[:120]),
                    text="",
                    parts=(ContentPart(kind="image", ref=reference, media_type="image/jpeg"),),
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
        """公众号图片：优先用 `PicUrl` 直链，没有则用 `MediaId` 换临时素材。"""
        if part.kind != "image" or not part.ref:
            return None
        if part.ref.startswith("https://"):
            data, content_type = await transports.get_bytes(part.ref)
        else:
            token = await self._token(f"wechat:{self.config['app_id']}")
            data, content_type = await transports.get_bytes(
                f"{_API_BASE}/cgi-bin/media/get",
                params={"access_token": token, "media_id": part.ref},
            )
        media_type = content_type if content_type.startswith("image/") else "image/jpeg"
        return DownloadedMedia(data=data, filename=f"{part.ref[-24:]}.jpg", media_type=media_type)

    async def send(self, message: InboundMessage, content: OutboundContent) -> None:
        cache_key = f"wechat:{self.config['app_id']}"
        token = await self._token(cache_key)
        payload = {
            "touser": message.subject.external_id,
            "msgtype": "text",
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
        """强制重新取一次 token，验证 AppID / AppSecret 仍然有效。"""
        transports.invalidate(f"wechat:{self.config['app_id']}")
        await self._token(f"wechat:{self.config['app_id']}", operation="微信连接检查")
        return "微信 access_token 获取成功"

    async def push(self, external_user_id: str, content: OutboundContent) -> None:
        """主动客服消息：与回复同一个接口，受 48 小时交互窗口限制。"""
        fake = InboundMessage(
            channel=self.ref,
            event_id="push",
            subject=Subject(external_id=external_user_id),
            text=content.text,
            reply_context={"open_id": external_user_id},
        )
        await self.send(fake, content)

    async def _token(self, cache_key: str, *, operation: str = "微信获取 access_token") -> str:
        return await transports.access_token(
            cache_key,
            _TOKEN_URL,
            params={
                "grant_type": "client_credential",
                "appid": self.config["app_id"],
                "secret": self.config["app_secret"],
            },
            operation=operation,
        )

    async def _post(self, token: str, payload: dict[str, Any]) -> None:
        await transports.send_text(
            _SEND_URL,
            payload,
            params={"access_token": token},
            operation="微信发送回复",
        )

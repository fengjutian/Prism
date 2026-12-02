"""微信公众号（服务号 / 订阅号）消息回调。

支持两种模式：

- 明文模式：`signature = sha1(sort(token, timestamp, nonce))`；
- 安全模式：XML 里带 `<Encrypt>`，用 `msg_signature` + EncodingAESKey 解密，
  `receive_id` 是公众号 `app_id`。

和企微一样，回调先 200，再用 access_token 调客服消息接口主动回复。
未配置 EncodingAESKey 时按明文模式处理；配置了也仍兼容明文请求。

不支持：模板消息、网页授权、个人微信（没有官方协议）。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from defusedxml import ElementTree
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.errors import AppError, ErrorCode
from app.services.channels import delivery, wework
from app.services.channels.adapters.base import (
    ChannelAdapter,
    ConfigField,
    clip_reply,
    register,
    require_text,
)
from app.services.channels.types import (
    ChannelDeliveryError,
    InboundEvent,
    VerificationChallenge,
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
        raise AppError(ErrorCode.VALIDATION_ERROR, "微信回调不是合法 XML", status_code=400) from exc
    return {child.tag: (child.text or "") for child in root}


def _require_param(query: Mapping[str, str], name: str) -> str:
    value = query.get(name) or ""
    if not value:
        raise AppError(ErrorCode.UNAUTHORIZED, f"微信回调缺少 {name}", status_code=401)
    return value


class WeChatAdapter(ChannelAdapter):
    kind = "wechat"
    label = "微信公众号"
    description = "微信公众号文本消息：明文或安全模式回调，回复走客服消息接口。"
    config_model = WeChatConfig
    secret_fields = ("app_secret", "token", "encoding_aes_key")
    config_fields = (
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

    def verify(
        self,
        config: dict[str, Any],
        *,
        query: Mapping[str, str],
    ) -> VerificationChallenge | None:
        timestamp = _require_param(query, "timestamp")
        nonce = _require_param(query, "nonce")
        received = _require_param(query, "signature")
        expected = wework.signature(config["token"], timestamp, nonce)
        if expected != received:
            raise AppError(ErrorCode.FORBIDDEN, "微信签名校验失败", status_code=403)
        return VerificationChallenge(body=query.get("echostr") or "")

    def parse(
        self,
        config: dict[str, Any],
        *,
        headers: Mapping[str, str],
        query: Mapping[str, str],
        body: bytes,
    ) -> InboundEvent | None:
        timestamp = _require_param(query, "timestamp")
        nonce = _require_param(query, "nonce")
        try:
            outer = _parse_xml(body.decode("utf-8"))
        except UnicodeDecodeError as exc:
            raise AppError(ErrorCode.VALIDATION_ERROR, "微信回调不是 UTF-8", status_code=400) from exc

        encrypted = outer.get("Encrypt") or ""
        if encrypted:
            aes_key = config.get("encoding_aes_key") or ""
            if not aes_key:
                raise AppError(
                    ErrorCode.VALIDATION_ERROR,
                    "收到安全模式消息但未配置 EncodingAESKey",
                    status_code=400,
                )
            received = query.get("msg_signature") or ""
            if not wework.verify_signature(config["token"], timestamp, nonce, encrypted, received):
                raise AppError(ErrorCode.FORBIDDEN, "微信签名校验失败", status_code=403)
            try:
                plain = wework.decrypt(encrypted, aes_key, config["app_id"])
            except wework.WeWorkCryptoError as exc:
                raise AppError(ErrorCode.VALIDATION_ERROR, "微信消息解密失败", status_code=400) from exc
            fields = _parse_xml(plain)
        else:
            received = query.get("signature") or ""
            expected = wework.signature(config["token"], timestamp, nonce)
            if not received or expected != received:
                raise AppError(ErrorCode.FORBIDDEN, "微信签名校验失败", status_code=403)
            fields = outer

        if fields.get("MsgType") != "text":
            return None
        text = str(fields.get("Content") or "").strip()
        if not text:
            return None
        external_user_id = str(fields.get("FromUserName") or "").strip()
        if not external_user_id:
            raise AppError(ErrorCode.VALIDATION_ERROR, "微信消息缺少发送人", status_code=422)
        event_id = str(fields.get("MsgId") or "").strip()
        if not event_id:
            event_id = "sha1:" + wework.signature("", "", "", encrypted or body.hex())
        return InboundEvent(
            event_id=event_id[:200],
            external_user_id=external_user_id[:120],
            text=require_text(text),
            reply_data={"open_id": external_user_id},
        )

    async def send(self, config: dict[str, Any], event: InboundEvent, text: str) -> None:
        cache_key = f"wechat:{config['app_id']}"
        token = await delivery.access_token(
            cache_key,
            _TOKEN_URL,
            params={
                "grant_type": "client_credential",
                "appid": config["app_id"],
                "secret": config["app_secret"],
            },
            operation="微信获取 access_token",
        )
        payload = {
            "touser": event.external_user_id,
            "msgtype": "text",
            "text": {"content": clip_reply(text)},
        }
        try:
            await self._post(token, payload)
        except ChannelDeliveryError as exc:
            if not delivery.is_token_error(exc.code):
                raise
            delivery.invalidate(cache_key)
            token = await delivery.access_token(
                cache_key,
                _TOKEN_URL,
                params={
                    "grant_type": "client_credential",
                    "appid": config["app_id"],
                    "secret": config["app_secret"],
                },
                operation="微信获取 access_token",
            )
            await self._post(token, payload)

    async def probe(self, config: dict[str, Any]) -> str:
        """强制重新取一次 token，验证 AppID / AppSecret 仍然有效。"""
        cache_key = f"wechat:{config['app_id']}"
        delivery.invalidate(cache_key)
        await delivery.access_token(
            cache_key,
            _TOKEN_URL,
            params={
                "grant_type": "client_credential",
                "appid": config["app_id"],
                "secret": config["app_secret"],
            },
            operation="微信连接检查",
        )
        return "微信 access_token 获取成功"

    async def push(self, config: dict[str, Any], external_user_id: str, text: str) -> None:
        """主动客服消息：与回复同一个接口，受 48 小时交互窗口限制。"""
        await self.send(
            config,
            InboundEvent(
                event_id="push",
                external_user_id=external_user_id,
                text=text,
                reply_data={"open_id": external_user_id},
            ),
            text,
        )

    async def _post(self, token: str, payload: dict[str, Any]) -> None:
        await delivery.send_text(
            _SEND_URL,
            payload,
            params={"access_token": token},
            operation="微信发送回复",
        )


register(WeChatAdapter())

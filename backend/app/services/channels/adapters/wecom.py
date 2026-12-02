"""企业微信（自建应用回调）。

接入方式：企业微信管理后台 → 应用 → 接收消息 → 设置 API 接收。
URL 验证与消息回调都走同一套 `msg_signature` + AES 解密：

    msg_signature = sha1(sort(token, timestamp, nonce, Encrypt))

收到回调后立即 200，再由后台任务用 `access_token` 调
`cgi-bin/message/send` 主动回复——企业微信只等 5 秒，同步跑 Agent 会超时。

不支持：智能机器人（aibot）回调、群机器人（只支持出站）、图片/文件。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from defusedxml import ElementTree
from pydantic import BaseModel, ConfigDict, Field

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
        raise AppError(ErrorCode.VALIDATION_ERROR, "企业微信回调不是合法 XML", status_code=400) from exc
    return {child.tag: (child.text or "") for child in root}


def _require_param(query: Mapping[str, str], name: str) -> str:
    value = query.get(name) or ""
    if not value:
        raise AppError(ErrorCode.UNAUTHORIZED, f"企业微信回调缺少 {name}", status_code=401)
    return value


class WeComAdapter(ChannelAdapter):
    kind = "wecom"
    label = "企业微信"
    description = "企业微信自建应用：单聊与群聊文本消息，回复走应用消息接口。"
    config_model = WeComConfig
    secret_fields = ("corp_secret", "token", "encoding_aes_key")
    config_fields = (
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

    def verify(
        self,
        config: dict[str, Any],
        *,
        query: Mapping[str, str],
    ) -> VerificationChallenge | None:
        encrypted = _require_param(query, "echostr")
        timestamp = _require_param(query, "timestamp")
        nonce = _require_param(query, "nonce")
        received = _require_param(query, "msg_signature")
        if not wework.verify_signature(config["token"], timestamp, nonce, encrypted, received):
            raise AppError(ErrorCode.FORBIDDEN, "企业微信签名校验失败", status_code=403)
        try:
            plain = wework.decrypt(encrypted, config["encoding_aes_key"], config["corp_id"])
        except wework.WeWorkCryptoError as exc:
            raise AppError(ErrorCode.VALIDATION_ERROR, "企业微信 echostr 解密失败", status_code=400) from exc
        return VerificationChallenge(body=plain)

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
        received = _require_param(query, "msg_signature")
        try:
            outer = _parse_xml(body.decode("utf-8"))
        except UnicodeDecodeError as exc:
            raise AppError(ErrorCode.VALIDATION_ERROR, "企业微信回调不是 UTF-8", status_code=400) from exc
        encrypted = outer.get("Encrypt") or ""
        if not encrypted:
            raise AppError(ErrorCode.VALIDATION_ERROR, "企业微信回调缺少 Encrypt", status_code=400)
        if not wework.verify_signature(config["token"], timestamp, nonce, encrypted, received):
            raise AppError(ErrorCode.FORBIDDEN, "企业微信签名校验失败", status_code=403)
        try:
            plain = wework.decrypt(encrypted, config["encoding_aes_key"], config["corp_id"])
        except wework.WeWorkCryptoError as exc:
            raise AppError(ErrorCode.VALIDATION_ERROR, "企业微信消息解密失败", status_code=400) from exc

        fields = _parse_xml(plain)
        if fields.get("MsgType") != "text":
            return None
        text = str(fields.get("Content") or "").strip()
        if not text:
            return None
        external_user_id = str(fields.get("FromUserName") or "").strip()
        if not external_user_id:
            raise AppError(ErrorCode.VALIDATION_ERROR, "企业微信消息缺少发送人", status_code=422)
        event_id = str(fields.get("MsgId") or "").strip()
        if not event_id:
            event_id = "sha1:" + wework.signature("", "", "", encrypted)
        return InboundEvent(
            event_id=event_id[:200],
            external_user_id=external_user_id[:120],
            text=require_text(text),
            reply_data={"agent_id": int(config["agent_id"])},
        )

    async def send(self, config: dict[str, Any], event: InboundEvent, text: str) -> None:
        cache_key = f"wecom:{config['corp_id']}"
        token = await delivery.access_token(
            cache_key,
            _TOKEN_URL,
            params={
                "corpid": config["corp_id"],
                "corpsecret": config["corp_secret"],
            },
            operation="企业微信获取 access_token",
        )
        payload = {
            "touser": event.external_user_id,
            "msgtype": "text",
            "agentid": int(config["agent_id"]),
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
                    "corpid": config["corp_id"],
                    "corpsecret": config["corp_secret"],
                },
                operation="企业微信获取 access_token",
            )
            await self._post(token, payload)

    async def probe(self, config: dict[str, Any]) -> str:
        """强制重新取一次 token，验证 CorpID / Secret 仍然有效。"""
        cache_key = f"wecom:{config['corp_id']}"
        delivery.invalidate(cache_key)
        await delivery.access_token(
            cache_key,
            _TOKEN_URL,
            params={
                "corpid": config["corp_id"],
                "corpsecret": config["corp_secret"],
            },
            operation="企业微信连接检查",
        )
        return "企业微信 access_token 获取成功"

    async def push(self, config: dict[str, Any], external_user_id: str, text: str) -> None:
        """主动消息与应用回复走同一个接口，只是没有入站事件。"""
        await self.send(
            config,
            InboundEvent(
                event_id="push",
                external_user_id=external_user_id,
                text=text,
                reply_data={"agent_id": int(config["agent_id"])},
            ),
            text,
        )

    async def _post(self, token: str, payload: dict[str, Any]) -> None:
        await delivery.send_text(
            _SEND_URL,
            payload,
            params={"access_token": token},
            operation="企业微信发送回复",
        )


register(WeComAdapter())

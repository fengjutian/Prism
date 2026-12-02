"""渠道适配层的公共类型。

适配器只做三件事：校验平台签名/解密、把平台事件转成 `InboundEvent`、
把 Agent 回复投递回平台。会话、配额、审计、去重都在平台无关层完成。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


class ChannelDeliveryError(RuntimeError):
    """回复投递失败。

    只携带平台返回的错误码与安全描述：**不能**把请求 URL 或响应原文塞进
    message——微信公众号的 access_token 就在 URL 查询串里。
    """

    def __init__(self, message: str, *, code: str | int | None = None) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class InboundEvent:
    """一条已经通过平台验签的文本消息。"""

    event_id: str
    external_user_id: str
    text: str
    # 平台回复所需的路由信息（钉钉 sessionWebhook、微信 OpenID、企业微信 AgentID…）。
    # 只在本进程内使用，不落库、不进审计。
    reply_data: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class VerificationChallenge:
    """URL 验证请求的应答（企业微信要解密后的 echostr）。"""

    body: str
    media_type: str = "text/plain"

"""渠道适配器基类与注册表。

适配器是**协议边界**：进入这里之前，请求是平台原始字节；离开这里之后，
是一条已经验签的文本消息。适配器之间不共享状态，新增平台只需实现
`parse` / `send`（以及需要时 `verify`）。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, ClassVar

from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, ValidationError

from app.core.errors import AppError, ErrorCode
from app.services.channels.types import InboundEvent, VerificationChallenge

MAX_TEXT_CHARS = 30000
MAX_REPLY_CHARS = 4000


@dataclass(frozen=True)
class ConfigField:
    """给前端表单用的静态元数据；密码字段只声明类型，不返回值。"""

    name: str
    label: str
    kind: str = "text"
    required: bool = True
    placeholder: str = ""
    help: str = ""


class ChannelAdapter:
    kind: ClassVar[str]
    label: ClassVar[str]
    description: ClassVar[str]
    config_model: ClassVar[type[BaseModel]]
    secret_fields: ClassVar[tuple[str, ...]]
    config_fields: ClassVar[tuple[ConfigField, ...]]

    def validate(self, config: dict[str, Any]) -> dict[str, Any]:
        try:
            return self.config_model.model_validate(config).model_dump()
        except ValidationError as exc:
            # errors(include_input=False) 才安全：默认会把凭据原文带进响应。
            details = [
                {
                    "field": ".".join(str(part) for part in error["loc"]),
                    "message": error["msg"],
                }
                for error in exc.errors(include_input=False, include_url=False)
            ]
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                f"{self.label}配置不合法",
                status_code=422,
                details=details,
            ) from exc

    def verify(
        self,
        config: dict[str, Any],
        *,
        query: Mapping[str, str],
    ) -> VerificationChallenge | None:
        """URL 验证（企业微信 / 公众号的 GET）。钉钉没有这一步。"""
        return None

    def parse(
        self,
        config: dict[str, Any],
        *,
        headers: Mapping[str, str],
        query: Mapping[str, str],
        body: bytes,
    ) -> InboundEvent | None:
        """验签并解析。返回 None 表示「合法但不需要回复的事件」。"""
        raise NotImplementedError

    def ack(self) -> PlainTextResponse:
        """平台回调的即时应答；真正的回复走主动推送。"""
        return PlainTextResponse("", status_code=200)

    async def send(self, config: dict[str, Any], event: InboundEvent, text: str) -> None:
        raise NotImplementedError

    async def probe(self, config: dict[str, Any]) -> str:
        """用已保存的凭据做一次平台连通性检查，返回可展示的成功说明。

        失败时抛 `ChannelDeliveryError`（不包含凭据/URL）；调用方只把安全摘要
        回给界面。默认不支持，适配器按需覆盖。
        """
        raise NotImplementedError

    async def push(self, config: dict[str, Any], external_user_id: str, text: str) -> None:
        """主动给某个外部用户发一条消息，不运行 Agent。

        与 `send` 的区别：`send` 是回复入站事件（可能依赖事件里的临时
        webhook），`push` 只有用户 id，必须走平台的应用消息接口。
        """
        raise NotImplementedError


_ADAPTERS: dict[str, ChannelAdapter] = {}


def register(adapter: ChannelAdapter) -> ChannelAdapter:
    _ADAPTERS[adapter.kind] = adapter
    return adapter


def get_adapter(kind: str) -> ChannelAdapter:
    adapter = _ADAPTERS.get(kind)
    if adapter is None:
        raise AppError(ErrorCode.VALIDATION_ERROR, f"未知渠道类型 {kind}", status_code=422)
    return adapter


def all_adapters() -> list[ChannelAdapter]:
    return list(_ADAPTERS.values())


def require_text(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        raise AppError(ErrorCode.VALIDATION_ERROR, "消息内容为空", status_code=422)
    return text[:MAX_TEXT_CHARS]


def clip_reply(text: str) -> str:
    return text[:MAX_REPLY_CHARS]

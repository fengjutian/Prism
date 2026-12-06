"""渠道适配器的基类与公共工具。

适配器是**协议边界**：进入这里之前，请求是平台原始字节；离开这里之后，
是一条已经验签的 `InboundMessage`。适配器之间不共享状态，新增平台只需
实现 `parse_inbound` / `send`（以及需要时 `verify` / `push`）。

与宿主的唯一耦合是 `ErrorCode`→这里换成了自己的 `GatewayError`：
包要能独立安装，不能 import 宿主的错误模块。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, ClassVar

from pydantic import BaseModel, ValidationError

from prism_gateway.errors import ConfigError
from prism_gateway.models import (
    ChannelCapabilities,
    ChannelRef,
    ContentPart,
    DownloadedMedia,
    GatewayResponse,
    InboundMessage,
    OutboundContent,
    VerificationChallenge,
)

MAX_TEXT_CHARS = 30000
MAX_REPLY_CHARS = 4000


@dataclass(frozen=True)
class ConfigField:
    """给宿主表单用的静态元数据；密码字段只声明类型，不返回值。"""

    name: str
    label: str
    kind: str = "text"
    required: bool = True
    placeholder: str = ""
    help: str = ""


class BaseChannel:
    """一个**已绑定配置**的渠道实例。

    配置在构造时注入并归一化，之后所有方法都不再接收 config 参数：
    这样适配器内部可以放心缓存派生值，也不会出现「同一个渠道两次调用
    传了不同配置」的隐性 bug。
    """

    kind: ClassVar[str]
    label: ClassVar[str]
    description: ClassVar[str]
    config_model: ClassVar[type[BaseModel]]
    secret_fields: ClassVar[tuple[str, ...]] = ()
    config_fields: ClassVar[tuple[ConfigField, ...]] = ()
    capabilities: ClassVar[ChannelCapabilities] = ChannelCapabilities()

    def __init__(self, ref: ChannelRef, config: Mapping[str, Any]) -> None:
        self.ref = ref
        self.config: dict[str, Any] = dict(config)

    # ---- 配置 ---------------------------------------------------------

    @classmethod
    def validate_config(cls, config: Mapping[str, Any]) -> dict[str, Any]:
        """校验并归一化。失败时抛 `ConfigError`，**不回显提交的值**。"""
        try:
            return cls.config_model.model_validate(dict(config)).model_dump()
        except ValidationError as exc:
            # errors(include_input=False) 才安全：默认会把凭据原文带进响应。
            details = [
                {
                    "field": ".".join(str(part) for part in error["loc"]),
                    "message": error["msg"],
                }
                for error in exc.errors(include_input=False, include_url=False)
            ]
            raise ConfigError(f"{cls.label}配置不合法", details=details) from exc

    # ---- 入站 ---------------------------------------------------------

    def verify(
        self,
        *,
        query: Mapping[str, str],
        headers: Mapping[str, str] | None = None,
    ) -> VerificationChallenge | None:
        """URL 验证（企业微信 / 公众号的 GET）。钉钉没有这一步。"""
        return None

    def verify_callback(
        self,
        *,
        headers: Mapping[str, str],
        body: bytes,
    ) -> GatewayResponse | None:
        """回调体里的平台验证（飞书的 `url_verification`）。

        返回非空表示这次 POST 就是验证请求，宿主直接回这个 body；
        默认 None，不影响现有三个平台。
        """
        return None

    def parse_inbound(
        self,
        *,
        headers: Mapping[str, str],
        query: Mapping[str, str],
        body: bytes,
    ) -> InboundMessage | None:
        """验签并解析。返回 None 表示「合法但不需要回复的事件」。"""
        raise NotImplementedError

    def ack(self) -> GatewayResponse:
        """平台回调的即时应答；真正的回复走主动推送。"""
        return GatewayResponse()

    async def download_media(self, part: ContentPart) -> DownloadedMedia | None:
        """下载一个带 `ref` 的媒体部件；默认不支持。"""
        return None

    # ---- 出站 ---------------------------------------------------------

    async def send(self, message: InboundMessage, content: OutboundContent) -> None:
        """回复入站事件（可用 `message.reply_context` 里的临时路由）。"""
        raise NotImplementedError

    async def push(self, external_user_id: str, content: OutboundContent) -> None:
        """主动给某个外部用户发消息，不运行 Agent。

        与 `send` 的区别：`send` 是回复入站事件（可能依赖事件里的临时
        webhook），`push` 只有用户 id，必须走平台的应用消息接口。
        """
        raise NotImplementedError

    async def probe(self) -> str:
        """用已保存的凭据做一次平台连通性检查，返回可展示的成功说明。

        失败时抛 `DeliveryError`（不含凭据/URL）；调用方只把安全摘要回给界面。
        """
        raise NotImplementedError

    # ---- 生命周期（长连接类平台用）------------------------------------

    async def start(self) -> None:
        return None

    async def stop(self) -> None:
        return None


def require_text(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        raise ConfigError("消息内容为空")
    return text[:MAX_TEXT_CHARS]


def clip(text: str, limit: int = MAX_REPLY_CHARS) -> str:
    """按字符截断。按字节截断由 `manager.split_text` 统一负责。"""
    if limit <= 0:
        return text
    return text[:limit]


def clip_bytes(text: str, limit: int) -> str:
    """按 UTF-8 字节截断，且不切断多字节字符。

    企微 / 微信的正文上限是字节口径，用字符数近似会让中文超限。
    """
    if limit <= 0:
        return text
    encoded = text.encode("utf-8")
    if len(encoded) <= limit:
        return text
    return encoded[:limit].decode("utf-8", errors="ignore")

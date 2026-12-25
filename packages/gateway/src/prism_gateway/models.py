"""公共数据模型：宿主与渠道之间唯一共享的语言。

这里刻意不放任何宿主概念（租户、会话、run、配额）：网关不知道这些，
也不该知道。宿主拿到的就是「一条已经验签的消息」和「一段要发出去的文本」。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

PartKind = Literal["text", "image", "file", "audio", "video"]
EventType = Literal["delta", "message", "completed", "error"]

# 平台消息类型 → 统一 part 名。各家的叫法不一样（钉钉 picture、企微 voice、
# 微信 shortvideo），宿主只该看到一套词汇。
_PART_KIND_ALIASES = {
    "picture": "image",
    "image": "image",
    "voice": "audio",
    "audio": "audio",
    "shortvideo": "video",
    "video": "video",
    "file": "file",
    "richtext": "rich_text",
    "markdown": "markdown",
    "location": "location",
    "link": "link",
}


def unsupported_part_kind(raw: str) -> str:
    """把平台消息类型归一成可透出的 part 名；未知类型保留小写原值。

    这个函数只用于「宿主暂时处理不了」的降级路径：不猜测内容，也不把
    平台内部字段（media_id、downloadCode）带出去。
    """
    value = (raw or "").strip().lower()
    if not value:
        return "unknown"
    return _PART_KIND_ALIASES.get(value, value)


def utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class ChannelRef:
    """渠道实例的不透明句柄。

    `channel_id` 由宿主生成（本仓是 UUID），包只把它当作 key 与日志字段，
    不解释它的含义，也不知道它属于哪个租户。
    """

    channel_id: str
    kind: str
    label: str = ""

    def __str__(self) -> str:  # 日志里只该出现 id，不该出现凭据
        return f"{self.kind}:{self.channel_id}"


@dataclass(frozen=True)
class Subject:
    """平台侧的发件人（或群）。

    `external_id` 是平台自己的 id：钉钉 staffId、企微 UserID、公众号 OpenID。
    宿主用它做会话绑定，包只用它决定「回复发给谁」。
    """

    external_id: str
    is_group: bool = False
    display_name: str | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ContentPart:
    """统一的内容部件。

    `text` / `url` 是显式内容；`ref` 是**平台内部句柄**（飞书 image_key、
    微信 MediaId 等），只在本进程内交给适配器下载，不落库、不进日志。
    """

    kind: PartKind
    text: str = ""
    url: str = ""
    filename: str = ""
    media_type: str = ""
    size: int = 0
    ref: str = ""


@dataclass(frozen=True)
class DownloadedMedia:
    """适配器下载回来的媒体字节。"""

    data: bytes
    filename: str
    media_type: str


@dataclass(frozen=True)
class InboundMessage:
    """一条已经通过平台验签 / 解密的消息。

    `reply_context` 是回复所需的路由信息（钉钉 `sessionWebhook` 之类），
    **只在本进程内使用**：不落库、不进审计、不进日志。
    """

    channel: ChannelRef
    event_id: str
    subject: Subject
    text: str
    parts: tuple[ContentPart, ...] = ()
    reply_context: Mapping[str, Any] = field(default_factory=dict)
    received_at: datetime = field(default_factory=utcnow)
    # 明确告诉宿主「这条消息里有我处理不了的东西」，而不是静默丢弃。
    unsupported_parts: tuple[str, ...] = ()

    @property
    def external_user_id(self) -> str:
        """别名：宿主里这个字段叫惯了 external_user_id。"""
        return self.subject.external_id


@dataclass(frozen=True)
class MessageEvent:
    """处理器 yield 的事件。

    - `delta`    增量文本（平台支持流式时才有意义）
    - `message`  一段完整文本（覆盖之前的增量缓冲）
    - `completed` 正常结束
    - `error`    失败的**终止**事件

    字段叫 `kind` / `content` / `error_message`，而不是 `type` / `text` / `error`：
    后三个都会和下面的构造器同名，在 dataclass 里会把默认值
    换成 classmethod，踩过两次就不想再踩第三次。
    """

    kind: EventType
    content: str = ""
    error_message: str = ""

    @classmethod
    def delta(cls, text: str) -> MessageEvent:
        return cls("delta", content=text)

    @classmethod
    def text(cls, text: str) -> MessageEvent:
        return cls("message", content=text)

    @classmethod
    def completed(cls) -> MessageEvent:
        return cls("completed")

    @classmethod
    def error(cls, message: str) -> MessageEvent:
        return cls("error", error_message=message)


@dataclass(frozen=True)
class OutboundContent:
    """要发出去的内容。v1 只有文本，媒体随 `ContentPart` 一起留着。"""

    text: str = ""
    parts: tuple[ContentPart, ...] = ()

    @classmethod
    def from_text(cls, text: str) -> OutboundContent:
        return cls(text=text)


@dataclass(frozen=True)
class ChannelCapabilities:
    """平台能力声明：切分与流式由 manager 按它统一决定。

    `max_bytes` 与 `max_chars` 同时存在是有原因的：企微与微信的正文上限
    按**字节**算，钉钉按字符算，一刀切 `max_chars` 会让企微超限。
    """

    streaming: bool = False
    media: bool = False
    max_chars: int = 4000
    max_bytes: int = 0  # 0 = 不限制
    typing: bool = False


@dataclass(frozen=True)
class VerificationChallenge:
    """URL 验证请求的应答（企业微信要解密后的 echostr）。"""

    body: str
    media_type: str = "text/plain"


@dataclass(frozen=True)
class GatewayResponse:
    """平台回调的即时应答。

    用元组式的小对象代替框架的 Response：包不该依赖 FastAPI，
    宿主把它翻译成自己的响应类型。
    """

    body: str = ""
    status_code: int = 200
    media_type: str = "text/plain"

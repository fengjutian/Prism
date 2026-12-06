"""prism-gateway：IM 渠道网关（独立包）。

把「平台协议」从宿主里切出来：包负责验签 / 解密 / 解析 / 发送 / 调度，
宿主负责租户、去重、审计、配额、会话与跑 Agent。

最小用法：

```python
from prism_gateway import ChannelManager, InboundMessage, MessageEvent, registry


async def processor(message: InboundMessage):
    yield MessageEvent.text("收到：" + message.text)
    yield MessageEvent.completed()


manager = ChannelManager(processor=None)  # processor 由 run() 传入
channel = registry.build("dingtalk", {"client_id": "…", "client_secret": "…"}, channel_id="c1")
manager.attach(channel)
```

包的硬约束（CI 里用 AST 检查）：不 import fastapi / sqlalchemy / 宿主代码，
不读环境变量，不碰数据库。`pip install prism-gateway` 之后就能单独跑测试。
"""

from __future__ import annotations

# 触发内置渠道注册（import 即注册，见 channels/__init__.py）。
from prism_gateway import channels  # noqa: F401
from prism_gateway.channel import BaseChannel, ConfigField, clip, clip_bytes
from prism_gateway.errors import (
    BadRequest,
    BusyError,
    ConfigError,
    DeliveryError,
    Forbidden,
    GatewayError,
    Unauthorized,
)
from prism_gateway.manager import Admission, ChannelManager, Processor, ProcessResult
from prism_gateway.media import FileSystemMediaBackend, MediaBackend, StoredMedia
from prism_gateway.models import (
    ChannelCapabilities,
    ChannelRef,
    ContentPart,
    DownloadedMedia,
    GatewayResponse,
    InboundMessage,
    MessageEvent,
    OutboundContent,
    Subject,
    VerificationChallenge,
)
from prism_gateway.registry import (
    build,
    channel_classes,
    channel_kinds,
    get_channel_class,
    register,
    register_channel_kind,
)

__version__ = "0.1.0"

__all__ = [
    "Admission",
    "BadRequest",
    "BaseChannel",
    "BusyError",
    "ChannelCapabilities",
    "ChannelManager",
    "ChannelRef",
    "ConfigError",
    "ConfigField",
    "ContentPart",
    "DeliveryError",
    "DownloadedMedia",
    "FileSystemMediaBackend",
    "Forbidden",
    "GatewayError",
    "GatewayResponse",
    "InboundMessage",
    "MediaBackend",
    "MessageEvent",
    "OutboundContent",
    "ProcessResult",
    "Processor",
    "StoredMedia",
    "Subject",
    "Unauthorized",
    "VerificationChallenge",
    "build",
    "channel_classes",
    "channel_kinds",
    "clip",
    "clip_bytes",
    "get_channel_class",
    "register",
    "register_channel_kind",
]

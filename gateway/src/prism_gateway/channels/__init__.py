"""内置平台适配器。

**import 即注册**：注册表刻意不做目录扫描（见 `registry` 的说明）。
新增一个平台 = 在这里加一行 import 与一行 `registry.register`。
"""

from __future__ import annotations

from prism_gateway import registry
from prism_gateway.channels.dingtalk import DingTalkChannel
from prism_gateway.channels.discord import DiscordChannel
from prism_gateway.channels.feishu import FeishuChannel
from prism_gateway.channels.telegram import TelegramChannel
from prism_gateway.channels.wechat import WeChatChannel
from prism_gateway.channels.wecom import WeComChannel

for _channel_class in (
    DingTalkChannel,
    WeComChannel,
    WeChatChannel,
    FeishuChannel,
    TelegramChannel,
    DiscordChannel,
):
    registry.register(_channel_class)

__all__ = [
    "DingTalkChannel",
    "DiscordChannel",
    "FeishuChannel",
    "TelegramChannel",
    "WeChatChannel",
    "WeComChannel",
]

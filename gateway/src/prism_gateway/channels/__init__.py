"""内置平台适配器。

**import 即注册**：注册表刻意不做目录扫描（见 `registry` 的说明）。
新增一个平台 = 在这里加一行 import + 一个 `BaseChannel` 子类。
"""

from __future__ import annotations

from prism_gateway.channels.dingtalk import DingTalkChannel
from prism_gateway.channels.wechat import WeChatChannel
from prism_gateway.channels.wecom import WeComChannel

__all__ = ["DingTalkChannel", "WeChatChannel", "WeComChannel"]

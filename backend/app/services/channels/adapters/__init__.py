"""内置渠道适配器。

导入本包会注册所有内置 kind；新增平台时在这里加一行 import。
"""

from __future__ import annotations

from app.services.channels.adapters import dingtalk, wechat, wecom  # noqa: F401
from app.services.channels.adapters.base import (
    ChannelAdapter,
    ConfigField,
    all_adapters,
    get_adapter,
)

__all__ = ["ChannelAdapter", "ConfigField", "all_adapters", "get_adapter"]

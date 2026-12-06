"""渠道类型注册表。

宿主通过它拿到「有哪些平台」「某个平台的表单字段与敏感字段」，
以及构造一个已绑定配置的实例（`build`）。

注册是**显式**的：包内 `channels/__init__.py` 逐个 import 触发注册，
不做目录扫描——扫描会把「装了哪个包」变成运行时行为，难排查也难测试。
`register()` 允许第三方覆盖同名类型吗？不允许：同名直接 `ValueError`，
避免同一个进程里两个实现悄悄抢同一个 kind。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from prism_gateway.channel import BaseChannel
from prism_gateway.errors import ConfigError
from prism_gateway.models import ChannelRef

_CLASSES: dict[str, type[BaseChannel]] = {}


def register(channel_class: type[BaseChannel]) -> type[BaseChannel]:
    kind = getattr(channel_class, "kind", "")
    if not kind:
        raise ValueError("渠道类必须声明 kind")
    existing = _CLASSES.get(kind)
    if existing is not None and existing is not channel_class:
        raise ValueError(f"渠道类型 {kind} 已经注册过：{existing.__module__}.{existing.__name__}")
    _CLASSES[kind] = channel_class
    return channel_class


# 对第三方更直白的名字；行为与 `register` 完全一致（同名冲突抛 ValueError）。
register_channel_kind = register


def get_channel_class(kind: str) -> type[BaseChannel]:
    channel_class = _CLASSES.get(kind)
    if channel_class is None:
        raise ConfigError(f"未知渠道类型 {kind}")
    return channel_class


def channel_classes() -> list[type[BaseChannel]]:
    """按注册顺序返回全部类型（宿主用它渲染表单）。"""
    return list(_CLASSES.values())


def channel_kinds() -> list[str]:
    return list(_CLASSES)


def build(
    kind: str,
    config: Mapping[str, Any],
    *,
    channel_id: str = "",
    label: str = "",
) -> BaseChannel:
    """校验配置并构造实例。

    `channel_id` 允许为空：连接检查要用**草稿配置**构造一个临时实例，
    此时还没有记录 id。
    """
    channel_class = get_channel_class(kind)
    validated = channel_class.validate_config(config)
    ref = ChannelRef(channel_id=channel_id or "", kind=kind, label=label)
    return channel_class(ref, validated)

"""Prism 插件 v3 的数据模型。

这一层只描述「一个插件包里有什么」，不负责解析清单，也不负责启动进程。
清单解析在 :mod:`app.services.plugins.manifest`，运行时在后续阶段接入。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.services.integrations.plugins import ConfigField, PluginApp

LocalizedText = dict[str, str]


@dataclass(frozen=True)
class RuntimeSpec:
    """插件进程的运行时约定。"""

    language: str = "python"
    python: str = ""
    entrypoint: str = "main"
    timeout_seconds: float = 30.0
    idle_timeout_seconds: float = 300.0
    memory_mb: int = 0


@dataclass(frozen=True)
class Permissions:
    """清单里声明的权限。

    注意：这些是**声明**，不是操作系统级沙箱。插件仍以宿主用户身份运行，
    能读文件、能联网；这里只用于展示、审计和后续更强隔离的输入。
    """

    network: tuple[str, ...] = ()
    filesystem: tuple[str, ...] = ()
    secrets: tuple[str, ...] = ()


@dataclass(frozen=True)
class ToolComponent:
    id: str
    name: LocalizedText
    description: str
    entry: str
    class_name: str
    input_schema: dict[str, Any]
    read_only: bool = False
    requires_approval: bool = False
    timeout_seconds: float | None = None
    config_fields: tuple[ConfigField, ...] = ()
    renderer: str = ""
    ui_entry: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class HookComponent:
    id: str
    entry: str
    class_name: str
    events: tuple[str, ...] = ("before_tool", "after_tool")
    timeout_seconds: float | None = None
    config_fields: tuple[ConfigField, ...] = ()
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class GenericComponent:
    """尚未接入运行时的组件类型（model / app / channel / datasource / trigger）。

    先保留清单信息，避免插件作者写了新类型却被静默丢弃；真正的执行在后续阶段
    接入时会补上各自的字段校验。
    """

    type: str
    id: str
    name: LocalizedText
    description: str = ""
    entry: str = ""
    class_name: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class PluginPackage:
    """一个已通过清单校验的插件包。"""

    api_version: str
    id: str
    version: str
    name: LocalizedText
    description: str
    author_name: str
    author_homepage: str
    license: str
    icon: str
    tags: tuple[str, ...]
    group: str
    runtime: RuntimeSpec
    permissions: Permissions
    requirements: str
    tools: tuple[ToolComponent, ...]
    hooks: tuple[HookComponent, ...]
    skill_names: tuple[str, ...]
    skill_path: str
    other_components: tuple[GenericComponent, ...]
    apps: tuple[PluginApp, ...]
    directory: Path
    legacy: bool = False
    raw: dict[str, Any] = field(default_factory=dict)

    def tool_full_name(self, tool: ToolComponent) -> str:
        """工具在租户工具表里的名字。

        v2 一个插件就是一个工具，名字保持裸插件名；v3 一个包可以有多个组件，
        必须带上插件前缀，否则两个插件同名工具会在同一个租户里冲突。
        """
        if self.legacy and len(self.tools) == 1:
            return self.id
        return f"{self.id}.{tool.id}"

    @property
    def has_components(self) -> bool:
        return bool(self.tools or self.hooks or self.skill_names or self.other_components)

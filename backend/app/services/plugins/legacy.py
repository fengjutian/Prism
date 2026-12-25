"""把现有 v2 的 `plugin.json` 适配成 v3 视图。

v3 运行时尚未接管 v2 插件，但插件管理界面、市场详情和后续的升级逻辑都需要
一个统一的「包 → 组件」视图。这里只做映射，不改变 v2 的执行路径。
"""

from __future__ import annotations

from app.services.integrations.plugins import PluginSpec
from app.services.plugins.models import (
    HookComponent,
    Permissions,
    PluginPackage,
    RuntimeSpec,
    ToolComponent,
)


def legacy_package(spec: PluginSpec) -> PluginPackage:
    """把一份 v2 PluginSpec 映射为只有单个组件的 PluginPackage。"""
    tools: tuple[ToolComponent, ...] = ()
    hooks: tuple[HookComponent, ...] = ()
    skill_names: tuple[str, ...] = ()
    skill_path = ""

    if spec.kind == "tool":
        tools = (
            ToolComponent(
                id=spec.name,
                name={"en": spec.name},
                description=spec.description,
                entry=spec.entry,
                class_name="",
                input_schema=spec.input_schema,
                read_only=spec.read_only,
                requires_approval=spec.requires_approval,
                timeout_seconds=spec.timeout_seconds,
                config_fields=spec.config_fields,
                renderer=spec.renderer,
                ui_entry=spec.ui_entry,
                raw=spec.to_dict(),
            ),
        )
    elif spec.kind == "hook":
        hooks = (
            HookComponent(
                id=spec.name,
                entry=spec.entry,
                class_name="",
                events=spec.hook_events,
                timeout_seconds=spec.timeout_seconds,
                raw=spec.to_dict(),
            ),
        )
    elif spec.kind == "skill":
        skill_names = spec.skill_names
        skill_path = "skills"

    return PluginPackage(
        api_version="prism.plugin/v2",
        id=spec.name,
        version=spec.version,
        name={"en": spec.name},
        description=spec.description,
        author_name="",
        author_homepage="",
        license="",
        icon=spec.icon,
        tags=(),
        group=spec.group,
        runtime=RuntimeSpec(
            language="python",
            entrypoint="main",
            timeout_seconds=spec.timeout_seconds,
        ),
        permissions=Permissions(),
        requirements="",
        tools=tools,
        hooks=hooks,
        skill_names=skill_names,
        skill_path=skill_path,
        other_components=(),
        apps=spec.apps,
        directory=spec.directory,
        legacy=True,
        raw=spec.to_dict(),
    )

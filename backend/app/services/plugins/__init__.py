"""Prism 插件 v3 领域层（清单、发现、兼容适配；运行时在后续阶段接入）。"""

from app.services.plugins.discovery import discover_packages, find_package, load_package
from app.services.plugins.manifest import API_VERSION, MANIFEST_FILENAME, build_package, load_manifest
from app.services.plugins.models import (
    GenericComponent,
    HookComponent,
    Permissions,
    PluginPackage,
    RuntimeSpec,
    ToolComponent,
)

__all__ = [
    "API_VERSION",
    "MANIFEST_FILENAME",
    "GenericComponent",
    "HookComponent",
    "Permissions",
    "PluginPackage",
    "RuntimeSpec",
    "ToolComponent",
    "build_package",
    "discover_packages",
    "find_package",
    "load_manifest",
    "load_package",
]

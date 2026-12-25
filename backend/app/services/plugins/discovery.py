"""插件包发现：v3 `manifest.yaml` 优先，否则回退到 v2 `plugin.json`。"""

from __future__ import annotations

import logging
from pathlib import Path

from app.core.errors import AppError
from app.services.integrations import plugins as v2
from app.services.plugins import manifest as v3_manifest
from app.services.plugins.legacy import legacy_package
from app.services.plugins.models import PluginPackage

logger = logging.getLogger(__name__)


def plugin_root() -> Path:
    return v2.plugin_root()


def load_package(directory: Path) -> PluginPackage | None:
    """读一个插件目录。坏插件返回 None，不拖垮整个插件根目录。"""
    if not directory.is_dir():
        return None

    if v3_manifest.is_v3_directory(directory):
        try:
            return v3_manifest.load_manifest(directory)
        except AppError as exc:
            logger.warning("plugin manifest rejected: %s (%s)", directory, exc.message)
            return None

    spec = v2.load_plugin_spec(directory)
    if spec is None:
        return None
    return legacy_package(spec)


def discover_packages() -> list[PluginPackage]:
    root = plugin_root()
    if not root.is_dir():
        return []

    packages: list[PluginPackage] = []
    seen: dict[str, Path] = {}
    for child in sorted(root.iterdir()):
        if not child.is_dir():
            continue
        package = load_package(child)
        if package is None:
            continue
        if package.id in seen:
            logger.error(
                "duplicate plugin id %s in %s and %s; keeping %s",
                package.id,
                seen[package.id],
                child,
                seen[package.id],
            )
            continue
        seen[package.id] = child
        packages.append(package)
    return packages


def find_package(plugin_id: str) -> PluginPackage | None:
    for package in discover_packages():
        if package.id == plugin_id:
            return package
    return None

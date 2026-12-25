"""插件市场：运维投放的插件包目录，加上搜索、安装、卸载、上传。

**信任模型是本模块唯一需要认真读的部分。**

一条 ``plugin.json`` 里的 ``command`` 就是**一次任意进程启动**——把插件装进
插件目录，等于把任意代码放到宿主上跑。所以这里把权限拆成两半：

- **浏览市场**（搜索、详情）是只读的，任何有 ``read:tools`` 的人都能看。
  市场里放什么、谁写的，不影响看的人能不能执行它。
- **安装 / 卸载 / 上传**只给**平台超管**（``principal.platform_admin``），
  不是给租户管理员。租户管理员有 ``write:tools``，但那是「注册工具」的
  权限，不该顺带变成宿主级代码执行。

这与 ``docs/features/tools/plugin-protocol.md`` §3.3 是同一条论证，只是把信任
级别从「没有安装 API」抬到「安装 API 只给平台超管」——平台超管本来就是
能改代码、能部署的人。

市场本身是**目录**而不是数据库：市场的真相是「运维放了哪些插件包」，
放在文件系统里最省心，也让「市场条目 == 插件目录里的一个子目录」这件事
一眼可见。
"""

from __future__ import annotations

import io
import json
import logging
import shutil
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.services.artifacts.service import safe_relative_path
from app.services.integrations.plugins import (
    MANIFEST_FILENAME,
    PLUGIN_NAME_PATTERN,
    compare_versions,
    is_newer,
    plugin_root,
)
from app.services.plugins.discovery import discover_packages, load_package
from app.services.plugins.models import PluginPackage

logger = logging.getLogger(__name__)

# 上传的市场包体积上限。插件包是代码 + 可能的静态资源，不该是几百兆。
MAX_MARKET_PACKAGE_BYTES = 32 * 1024 * 1024
# 单个包里最多多少个文件——防「解压炸弹」（几万个空文件）。
MAX_MARKET_PACKAGE_FILES = 500
# 市场条目里的 `market` 段是**元数据**，不是执行配置。
MAX_MARKET_TEXT = 200


@dataclass(frozen=True)
class MarketPlugin:
    """市场里的一个插件条目。"""

    id: str
    name: str
    title: str
    description: str
    summary: str
    version: str
    kind: str
    author: str
    category: str
    group: str
    tags: list[str]
    icon: str
    permissions: list[str]
    read_only: bool
    renderer: str
    ui_entry: str
    input_schema: dict[str, Any]
    requires_approval: bool
    hooks: list[str]
    config_fields: list[dict[str, Any]]
    skills: list[str]
    # 已安装的版本（没装就是空串），以及「市场这个版本算不算升级」
    installed_version: str
    upgrade_available: bool
    # 条目所在目录。**不进 to_dict**——那是给前端的，路径不该外泄。
    directory: Path

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "summary": self.summary,
            "version": self.version,
            "kind": self.kind,
            "author": self.author,
            "category": self.category,
            "group": self.group,
            "tags": list(self.tags),
            "icon": self.icon,
            "permissions": list(self.permissions),
            "read_only": self.read_only,
            "renderer": self.renderer,
            "ui_entry": self.ui_entry,
            "input_schema": dict(self.input_schema),
            "requires_approval": self.requires_approval,
            "hooks": list(self.hooks),
            "config_fields": list(self.config_fields),
            "skills": list(self.skills),
            "installed": bool(self.installed_version),
            "installed_version": self.installed_version,
            "upgrade_available": self.upgrade_available,
        }


def market_root() -> Path:
    """市场根目录。配置为空时用仓库内置的 ``backend/market/plugins``。"""
    configured = (settings.plugin_market_dir or "").strip()
    if configured:
        return Path(configured).expanduser()
    return Path(__file__).resolve().parents[3] / "market" / "plugins"


def _clip(value: Any) -> str:
    return str(value or "").strip()[:MAX_MARKET_TEXT]


def _read_manifest_raw(directory: Path) -> dict[str, Any]:
    """读清单里的原始内容（只要 ``market`` 那一段，执行配置另有校验）。"""
    v3_path = directory / "manifest.yaml"
    if v3_path.is_file():
        try:
            data = yaml.safe_load(v3_path.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError):
            return {}
        return data if isinstance(data, dict) else {}

    path = directory / MANIFEST_FILENAME
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _market_meta(directory: Path) -> dict[str, Any]:
    meta = _read_manifest_raw(directory).get("market")
    return meta if isinstance(meta, dict) else {}


def _package_permissions(package: PluginPackage) -> list[str]:
    if package.legacy:
        raw = package.raw.get("permissions")
        if isinstance(raw, list):
            return [str(item) for item in raw]
        return []
    return [
        *[f"network:{item}" for item in package.permissions.network],
        *[f"filesystem:{item}" for item in package.permissions.filesystem],
        *[f"secret:{item}" for item in package.permissions.secrets],
    ]


def _package_kind(package: PluginPackage) -> str:
    """市场卡片上的主类型。v3 多组件包优先展示工具，其次钩子/技能。"""
    if package.tools:
        return "tool"
    if package.hooks:
        return "hook"
    if package.skill_names:
        return "skill"
    return "tool"


def _package_title(package: PluginPackage) -> str:
    return package.name.get("en") or next(iter(package.name.values()), package.id) or package.id


def _build_entry(directory: Path, package: PluginPackage, installed: dict[str, str]) -> MarketPlugin:
    meta = _market_meta(directory)
    raw_tags = meta.get("tags")
    tag_list = raw_tags if isinstance(raw_tags, list) else list(package.tags)
    tool = package.tools[0] if package.tools else None
    installed_version = installed.get(package.id, "")
    return MarketPlugin(
        id=directory.name,
        name=package.id,
        title=_clip(meta.get("title")) or _package_title(package),
        description=package.description,
        summary=_clip(meta.get("summary")),
        version=package.version,
        kind=_package_kind(package),
        author=_clip(meta.get("author")) or package.author_name,
        category=_clip(meta.get("category")),
        group=package.group,
        tags=[str(tag).strip() for tag in tag_list if str(tag).strip()],
        icon=package.icon or _clip(meta.get("icon")),
        permissions=_package_permissions(package),
        read_only=tool.read_only if tool else False,
        renderer=tool.renderer if tool else "",
        ui_entry=tool.ui_entry if tool else "",
        input_schema=dict(tool.input_schema) if tool else {},
        requires_approval=tool.requires_approval if tool else False,
        hooks=sorted({event for hook in package.hooks for event in hook.events}),
        config_fields=[item.to_dict() for item in tool.config_fields] if tool else [],
        skills=list(package.skill_names),
        installed_version=installed_version,
        upgrade_available=bool(installed_version) and is_newer(package.version, installed_version),
        directory=directory,
    )


def discover_market(*, query: str = "", category: str = "") -> list[MarketPlugin]:
    """列出市场条目，可按关键词与分类过滤。

    坏条目（清单非法、目录名与插件名不一致）直接跳过——市场里放错一个
    不该让整个市场打不开。
    """
    root = market_root()
    if not root.is_dir():
        return []

    installed = {package.id: package.version for package in discover_packages()}
    entries: list[MarketPlugin] = []
    for directory in sorted(root.iterdir()):
        if not directory.is_dir():
            continue
        package = load_package(directory)
        if package is None:
            continue
        # 目录名必须与清单里的插件 id 一致：安装时目录名就是插件 id，
        # 两者不一致会让「市场里叫 A、装上叫 B」这种错位发生。
        if directory.name != package.id:
            logger.warning(
                "市场条目的目录名与清单里的插件 id 不一致，已跳过",
                extra={"fields": {"directory": directory.name, "name": package.id}},
            )
            continue
        entries.append(_build_entry(directory, package, installed))

    if category:
        entries = [entry for entry in entries if entry.category == category]
    keyword = (query or "").strip().lower()
    if keyword:
        entries = [entry for entry in entries if _matches(entry, keyword)]
    return entries


def _matches(entry: MarketPlugin, keyword: str) -> bool:
    haystack = " ".join(
        [
            entry.id,
            entry.name,
            entry.title,
            entry.description,
            entry.summary,
            entry.author,
            entry.category,
            " ".join(entry.tags),
        ]
    ).lower()
    return keyword in haystack


def find_market_plugin(plugin_id: str) -> MarketPlugin | None:
    """按 id 找一个市场条目。"""
    for entry in discover_market():
        if entry.id == plugin_id:
            return entry
    return None


def _validate_plugin_id(plugin_id: str) -> str:
    """条目 id 必须是合法的插件名——它同时是目录名，不能带路径分隔符。"""
    if not PLUGIN_NAME_PATTERN.match(plugin_id):
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"插件 id 不合法（{PLUGIN_NAME_PATTERN.pattern}）：{plugin_id!r}",
        )
    return plugin_id


def _resolve_inside(root: Path, plugin_id: str) -> Path:
    """算出 root 下的插件目录，并确认它没有跑出 root。"""
    target = (root / plugin_id).resolve()
    base = root.resolve()
    if base != target.parent:
        raise AppError(ErrorCode.VALIDATION_ERROR, "插件 id 不合法")
    return target


def install_market_plugin(plugin_id: str) -> MarketPlugin:
    """把市场条目复制进插件目录。

    复制而不是软链：插件目录是**执行**目录，软链会让「条目被删了但工具
    还注册着」这种状态变得无法察觉。

    已装过同一插件时返回 409——升级走 `upgrade_market_plugin`，
    两者的语义不同（装 vs 换），混在一起会让「我到底装了没有」变得含糊。
    """
    _validate_plugin_id(plugin_id)
    entry = find_market_plugin(plugin_id)
    if entry is None:
        raise AppError(ErrorCode.NOT_FOUND, f"市场里没有插件 {plugin_id}", status_code=404)

    root = plugin_root()
    root.mkdir(parents=True, exist_ok=True)
    target = _resolve_inside(root, plugin_id)
    if target.exists():
        raise AppError(ErrorCode.CONFLICT, f"插件 {plugin_id} 已经装在插件目录里", status_code=409)

    shutil.copytree(entry.directory, target)
    logger.info("已从市场安装插件", extra={"fields": {"plugin": plugin_id}})
    return find_market_plugin(plugin_id) or entry


def upgrade_market_plugin(plugin_id: str, *, allow_downgrade: bool = False) -> MarketPlugin:
    """把已安装的插件换成市场里的版本。

    规则：

    - 没装过 → 404（升级不是安装）；
    - 市场版本 == 已装版本 → 409，别让「点了一下没反应」变成常态；
    - 市场版本更旧 → 默认 409，只有显式 ``allow_downgrade`` 才换——
      自动降级会把「运维回滚了市场」变成「所有实例静默变旧」；
    - 换的时候**先落到同目录的临时目录，再整体换位**：中途失败时旧版本还在，
      不会留下一个半新半旧的插件目录。

    版本比较用 `compare_versions`（X.Y.Z 三元组），不是字符串比较：
    字符串比较会把 ``1.10.0`` 判成比 ``1.9.0`` 旧。
    """
    _validate_plugin_id(plugin_id)
    entry = find_market_plugin(plugin_id)
    if entry is None:
        raise AppError(ErrorCode.NOT_FOUND, f"市场里没有插件 {plugin_id}", status_code=404)

    root = plugin_root()
    target = _resolve_inside(root, plugin_id)
    if not target.exists():
        raise AppError(ErrorCode.NOT_FOUND, f"插件 {plugin_id} 还没有安装", status_code=404)

    current = load_package(target)
    current_version = current.version if current is not None else "0.0.0"
    if compare_versions(entry.version, current_version) == 0:
        raise AppError(
            ErrorCode.CONFLICT,
            f"插件 {plugin_id} 已经是 {current_version}",
            status_code=409,
        )
    if compare_versions(entry.version, current_version) < 0 and not allow_downgrade:
        raise AppError(
            ErrorCode.CONFLICT,
            f"市场版本 {entry.version} 低于已装版本 {current_version}；确实要回滚请显式允许降级",
            status_code=409,
        )

    _replace_directory(entry.directory, target)
    logger.info(
        "已升级插件",
        extra={
            "fields": {
                "plugin": plugin_id,
                "from": current_version,
                "to": entry.version,
            }
        },
    )
    return find_market_plugin(plugin_id) or entry


def _replace_directory(source: Path, target: Path) -> None:
    """用 source 替换 target：先复制到旁路目录，再换位，失败可回滚。"""
    parent = target.parent
    staging = Path(tempfile.mkdtemp(prefix=f".{target.name}-new-", dir=parent))
    backup = parent / f".{target.name}-old"
    try:
        shutil.copytree(source, staging / "pkg")
        if backup.exists():
            shutil.rmtree(backup)
        target.rename(backup)
        try:
            (staging / "pkg").rename(target)
        except OSError:
            backup.rename(target)
            raise
        shutil.rmtree(backup, ignore_errors=True)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def uninstall_market_plugin(plugin_id: str) -> None:
    """从插件目录移除一个已安装的插件。"""
    _validate_plugin_id(plugin_id)
    root = plugin_root()
    target = _resolve_inside(root, plugin_id)
    if not target.exists():
        raise AppError(ErrorCode.NOT_FOUND, f"插件 {plugin_id} 不在插件目录里", status_code=404)
    shutil.rmtree(target)
    logger.info("已卸载插件", extra={"fields": {"plugin": plugin_id}})


def publish_package(data: bytes, filename: str = "") -> MarketPlugin:
    """把一个 zip 插件包放进市场目录。

    只接受 zip，且逐个成员校验路径——``zipfile.extractall`` 的 zip-slip
    漏洞会把 ``../../`` 写到市场目录外面去。
    """
    if not data:
        raise AppError(ErrorCode.VALIDATION_ERROR, "插件包为空", status_code=422)
    if len(data) > MAX_MARKET_PACKAGE_BYTES:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"插件包超过体积上限（{MAX_MARKET_PACKAGE_BYTES // (1024 * 1024)} MB）",
            status_code=413,
        )

    with tempfile.TemporaryDirectory(prefix="plugin-market-") as tmp:
        staging = Path(tmp)
        try:
            with zipfile.ZipFile(_as_stream(data)) as archive:
                _extract_members(archive, staging)
        except zipfile.BadZipFile as exc:
            raise AppError(ErrorCode.VALIDATION_ERROR, "插件包不是合法的 zip 文件", status_code=422) from exc

        entry_dir = _locate_entry(staging)
        package = load_package(entry_dir)
        if package is None:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                "插件包里没有合法的 plugin.json 或 manifest.yaml",
                status_code=422,
            )
        plugin_id = _validate_plugin_id(package.id)

        root = market_root()
        root.mkdir(parents=True, exist_ok=True)
        target = _resolve_inside(root, plugin_id)
        if target.exists():
            raise AppError(ErrorCode.CONFLICT, f"市场里已经有插件 {plugin_id}", status_code=409)
        shutil.copytree(entry_dir, target)

    logger.info(
        "已发布市场插件包",
        extra={"fields": {"plugin": plugin_id, "filename": filename}},
    )
    entry = find_market_plugin(plugin_id)
    if entry is None:  # pragma: no cover - 刚发布却找不到，说明有并发删除
        raise AppError(ErrorCode.NOT_FOUND, f"市场里没有插件 {plugin_id}", status_code=404)
    return entry


def _as_stream(data: bytes):
    return io.BytesIO(data)


def _extract_members(archive: zipfile.ZipFile, destination: Path) -> None:
    """把 zip 成员解到 destination，逐个校验路径与体积。"""
    members = archive.infolist()
    if len(members) > MAX_MARKET_PACKAGE_FILES:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"插件包里的文件数超过上限（{MAX_MARKET_PACKAGE_FILES}）",
            status_code=413,
        )

    total = 0
    for member in members:
        if member.is_dir():
            continue
        relative = safe_relative_path(member.filename)
        if relative is None:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                f"插件包里包含非法路径：{member.filename}",
                status_code=422,
            )
        # 符号链接在 zip 里是「内容是路径的普通文件」，解出来就是个链接，
        # 指向市场目录之外——直接拒绝。
        if member.create_system == 3 and (member.external_attr >> 16) & 0o170000 == 0o120000:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                f"插件包里不允许符号链接：{member.filename}",
                status_code=422,
            )
        total += member.file_size
        if total > MAX_MARKET_PACKAGE_BYTES:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                f"插件包解压后超过体积上限（{MAX_MARKET_PACKAGE_BYTES // (1024 * 1024)} MB）",
                status_code=413,
            )
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        with archive.open(member) as source, target.open("wb") as sink:
            shutil.copyfileobj(source, sink)


def _locate_entry(staging: Path) -> Path:
    """找到包根目录：v2 的 plugin.json 或 v3 的 manifest.yaml。"""

    def has_manifest(directory: Path) -> bool:
        return (directory / MANIFEST_FILENAME).is_file() or (directory / "manifest.yaml").is_file()

    if has_manifest(staging):
        return staging
    for directory in sorted(staging.iterdir()):
        if directory.is_dir() and has_manifest(directory):
            return directory
    raise AppError(
        ErrorCode.VALIDATION_ERROR,
        "插件包里没有 plugin.json 或 manifest.yaml（包根目录或它的一层子目录里应当有）",
        status_code=422,
    )

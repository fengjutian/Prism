"""插件化工具协议：本地插件目录里的可发现工具。

一个插件是插件目录下的一个子目录，里面放一份 `plugin.json` 清单和它的实现。
平台负责发现、安装与执行；插件目录与市场目录都是**宿主目录**，装进来就是
任意进程启动，所以安装只给平台超管（见 `plugin_market.py` 的信任模型）。

安全边界（与 MCP 同一套立场，见 docs/features/tools/plugin-protocol.md）：

- 插件清单里的 ``command`` 属于运维配置，数据库里**只存插件名**；
- 插件子进程**拿不到主进程的环境变量**——不传 ``os.environ``，
  只给 PATH 等少数几个，数据库连接串与模型密钥不会漏给插件；
- 清单里不允许 ``env``，也不允许用依赖安装去改宿主环境。

隔离级别是**进程隔离**：插件崩了不影响主进程，但它仍以宿主用户身份运行、
能读文件、能联网。需要容器级隔离的场景用 ``execution_type=executor``。

清单 v2 的四个扩展维度：

- ``kind``：``tool`` / ``skill`` / ``hook``——一个插件可以贡献工具、技能，
  或者声明自己在运行时事件上被调用；
- ``version``：``X.Y.Z``，市场按它判断能不能升级（见 `plugin_market.py`）；
- ``config_fields``：声明「每个 Agent 各自填什么」，值由
  `plugin_config.py` 校验后随调用一起发给插件；
- ``ui``：``renderer``（内置渲染器白名单）或 ``entry``（插件自带前端入口）。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.security import ALL_PERMISSIONS, READ
from app.services.tooling.core.registry import assert_valid_schema

logger = logging.getLogger(__name__)

# 工具名规则与 dto.py 的 TOOL_NAME_PATTERN 保持一致：插件注册后就是普通工具，
# 名字必须过同一道校验，否则会出现"插件能发现但注册不进去"的夹缝。
PLUGIN_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_.-]{1,63}$")
MANIFEST_FILENAME = "plugin.json"
MAX_DESCRIPTION = 2000
MAX_TIMEOUT_SECONDS = 60.0
DEFAULT_TIMEOUT_SECONDS = 10.0
# 错误信息里回显插件自己的报错，最多这么多字符
MAX_ERROR_CHARS = 400

# 扩展点种类。`tool` 注册工具；`skill` 把插件里的 SKILL.md 导进技能库；
# `hook` 在运行时事件上被调用（协议见 docs/features/tools/plugin-hooks.md）。
PLUGIN_KINDS = ("tool", "skill", "hook")
DEFAULT_KIND = "tool"

# kind=hook 能订阅的事件。清单里用 `hooks` 声明，缺省两个都要。
HOOK_EVENTS = ("before_tool", "after_tool")

# 版本号：只接受 X.Y.Z。不引 semver 库——比较三元组就是全部需求，
# 而「宽松接受 1.2」会带来「1.2 vs 1.2.0 相等吗」这种没有答案的问题。
VERSION_PATTERN = re.compile(r"^\d+\.\d+\.\d+$")
DEFAULT_VERSION = "0.0.0"

# 前端渲染宿主支持的内置渲染器。**白名单式**：插件可以声明这几种之一，
# 或者用 `ui.entry` 自带前端（走 iframe 之外的宿主内 ESM，见 plugin-ui.md）。
PLUGIN_RENDERERS = ("json", "table", "keyvalue", "text")

# 每 Agent 配置字段。字段值随调用一起发给插件，不属于模型可见的工具参数。
CONFIG_FIELD_TYPES = ("text", "number", "boolean", "select")
MAX_CONFIG_FIELDS = 20
MAX_CONFIG_TEXT = 2000
MAX_SELECT_OPTIONS = 50
CONFIG_FIELD_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,31}$")

# 图标与分组：只用于界面展示，不参与执行。
MAX_ICON_CHARS = 2048
GROUP_PATTERN = re.compile(r"^[a-z0-9-]{1,64}$")

# 目录里的最大清单大小——清单是配置，不是数据。
MAX_MANIFEST_BYTES = 256 * 1024

# 侧栏应用：只允许同源托管在 ui/ 子树下的单文件 ESM，不接受远程地址。
APP_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
MAX_APPS = 20
MAX_APP_ENTRY_BYTES = 4 * 1024 * 1024
MAX_APP_NAME_CHARS = 64
MAX_APP_DESCRIPTION_CHARS = 200


def parse_version(text: str) -> tuple[int, int, int] | None:
    """把 ``X.Y.Z`` 解成三元组；格式不对返回 None。"""
    raw = (text or "").strip()
    if not VERSION_PATTERN.match(raw):
        return None
    major, minor, patch = raw.split(".")
    return int(major), int(minor), int(patch)


def compare_versions(left: str, right: str) -> int:
    """比较两个版本号，返回 -1 / 0 / 1。

    空版本按 ``0.0.0`` 处理：老清单没有版本字段，它比任何真实版本都旧，
    但不该因此被判定成「更不了」——所以升级判断用的是 ``>`` 而不是 ``!=``。
    """
    a = parse_version(left) or (0, 0, 0)
    b = parse_version(right) or (0, 0, 0)
    return (a > b) - (a < b)


def is_newer(candidate: str, installed: str) -> bool:
    """candidate 是否严格新于 installed。"""
    return compare_versions(candidate, installed) > 0


@dataclass(frozen=True)
class ConfigField:
    """一个「每 Agent 配置」字段的声明。

    只允许四种类型：文本、数字、布尔、单选。**不做自由 JSON**——
    插件的配置会进数据库并随每次调用发送，形状不固定就没有校验可言。
    """

    name: str
    type: str
    label: str
    required: bool
    default: Any
    options: tuple[str, ...]
    max_length: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "type": self.type,
            "label": self.label,
            "required": self.required,
            "default": self.default,
            "options": list(self.options),
            "max_length": self.max_length,
        }


@dataclass(frozen=True)
class PluginApp:
    """插件贡献的一个侧栏应用。入口只能是 ui/ 子树下的同源 ESM。"""

    app_id: str
    name: str
    labels: dict[str, str]
    description: str
    icon: str
    entry: str
    permission: str
    order: int

    def to_dict(self, plugin: str, version: str) -> dict[str, Any]:
        return {
            "id": self.app_id,
            "name": self.name,
            "labels": dict(self.labels),
            "description": self.description,
            "icon": self.icon,
            "entry": self.entry,
            "entry_url": f"/tools/plugins/{quote(plugin, safe='')}/ui/{quote(self.entry, safe='/')}",
            "permission": self.permission,
            "order": self.order,
            "plugin": plugin,
            "version": version,
        }


@dataclass(frozen=True)
class PluginSpec:
    """一份合法的插件清单。"""

    name: str
    description: str
    version: str
    input_schema: dict[str, Any]
    permissions: list[str]
    timeout_seconds: float
    read_only: bool
    requires_approval: bool
    command: list[str]
    directory: Path
    renderer: str = ""
    kind: str = DEFAULT_KIND
    icon: str = ""
    group: str = ""
    config_fields: tuple[ConfigField, ...] = field(default_factory=tuple)
    ui_entry: str = ""
    entry: str = ""
    # kind=skill 时，插件 skills/ 目录下的技能名（每个子目录一份 SKILL.md）
    skill_names: tuple[str, ...] = field(default_factory=tuple)
    # kind=hook 时订阅的事件
    hook_events: tuple[str, ...] = field(default_factory=tuple)
    apps: tuple[PluginApp, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        """给前端看的描述。不含命令行——那是运维配置，不必暴露给界面。"""
        ui: dict[str, Any] = {}
        if self.renderer:
            ui["renderer"] = self.renderer
        if self.ui_entry:
            ui["entry"] = self.ui_entry
        return {
            "name": self.name,
            "description": self.description,
            "version": self.version,
            "kind": self.kind,
            "icon": self.icon,
            "group": self.group,
            "input_schema": self.input_schema,
            "permissions": self.permissions,
            "timeout_seconds": self.timeout_seconds,
            "read_only": self.read_only,
            "requires_approval": self.requires_approval,
            "config_fields": [item.to_dict() for item in self.config_fields],
            "skills": list(self.skill_names),
            "hooks": list(self.hook_events),
            "ui": ui,
            "apps": [app.to_dict(self.name, self.version) for app in self.apps],
        }

    def default_config(self) -> dict[str, Any]:
        """按字段默认值拼一份初始配置。没有默认值的字段不出现。"""
        return {item.name: item.default for item in self.config_fields if item.default is not None}


def plugin_root() -> Path:
    """插件根目录。配置为空时用仓库内置的 ``backend/plugins``。"""
    configured = (settings.plugin_dir or "").strip()
    if configured:
        return Path(configured).expanduser()
    return Path(__file__).resolve().parents[3] / "plugins"


def _safe_relative_path(value: Any) -> str | None:
    """校验一个相对路径，返回 posix 形式；不合法返回 None。

    清单里的入口文件、UI 入口、技能目录都要过这里：``..``、绝对路径、
    Windows 盘符都可以把读写带出插件目录。
    """
    raw = str(value or "").strip().replace("\\", "/")
    if not raw:
        return None
    if raw.startswith("/") or ":" in raw:
        return None
    parts = [part for part in raw.split("/") if part not in ("", ".")]
    if not parts or any(part == ".." for part in parts):
        return None
    return "/".join(parts)


def _read_config_fields(raw: Any) -> tuple[ConfigField, ...]:
    """校验 ``config_fields`` 数组；不合法就抛 AppError。"""
    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise AppError(ErrorCode.VALIDATION_ERROR, "插件清单的 config_fields 必须是数组")
    if len(raw) > MAX_CONFIG_FIELDS:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"插件清单的 config_fields 最多 {MAX_CONFIG_FIELDS} 项",
        )

    fields: list[ConfigField] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            raise AppError(ErrorCode.VALIDATION_ERROR, "config_fields 的每一项必须是对象")
        name = str(item.get("name") or "").strip()
        if not CONFIG_FIELD_NAME.match(name):
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                f"config_fields 的字段名不合法（{CONFIG_FIELD_NAME.pattern}）：{name!r}",
            )
        if name in seen:
            raise AppError(ErrorCode.VALIDATION_ERROR, f"config_fields 字段名重复：{name}")
        seen.add(name)

        kind = str(item.get("type") or "text").strip()
        if kind not in CONFIG_FIELD_TYPES:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                f"config_fields.{name} 的 type 必须是 {'/'.join(CONFIG_FIELD_TYPES)} 之一",
            )

        options: tuple[str, ...] = ()
        if kind == "select":
            raw_options = item.get("options")
            if not isinstance(raw_options, list) or not raw_options:
                raise AppError(ErrorCode.VALIDATION_ERROR, f"config_fields.{name} 是单选但没有 options")
            options = tuple(str(option).strip() for option in raw_options)
            if any(not option for option in options) or len(options) > MAX_SELECT_OPTIONS:
                raise AppError(
                    ErrorCode.VALIDATION_ERROR,
                    f"config_fields.{name} 的 options 必须是非空字符串，最多 {MAX_SELECT_OPTIONS} 个",
                )

        raw_max = item.get("max_length")
        try:
            # 0 与「没写」必须分开：``or`` 会把 0 悄悄变成默认值，
            # 于是 max_length=0 这种明显写错的清单反而能装进来。
            max_length = MAX_CONFIG_TEXT if raw_max is None else int(raw_max)
        except (TypeError, ValueError) as exc:
            raise AppError(ErrorCode.VALIDATION_ERROR, f"config_fields.{name} 的 max_length 不是整数") from exc
        if not 0 < max_length <= MAX_CONFIG_TEXT:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                f"config_fields.{name} 的 max_length 必须在 (0, {MAX_CONFIG_TEXT}] 之间",
            )

        default = item.get("default")
        if kind == "select" and default is not None and str(default) not in options:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                f"config_fields.{name} 的默认值不在 options 里",
            )
        if kind == "number" and default is not None and not isinstance(default, int | float):
            raise AppError(ErrorCode.VALIDATION_ERROR, f"config_fields.{name} 的默认值必须是数字")
        if kind == "boolean" and default is not None and not isinstance(default, bool):
            raise AppError(ErrorCode.VALIDATION_ERROR, f"config_fields.{name} 的默认值必须是布尔")

        fields.append(
            ConfigField(
                name=name,
                type=kind,
                label=str(item.get("label") or name)[:120],
                required=bool(item.get("required") or False),
                default=default,
                options=options,
                max_length=max_length,
            )
        )
    return tuple(fields)


def _read_kind(raw: Any) -> str:
    kind = str(raw or DEFAULT_KIND).strip().lower()
    if kind not in PLUGIN_KINDS:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"插件的 kind 必须是 {'/'.join(PLUGIN_KINDS)} 之一：{kind!r}",
        )
    return kind


def _read_skill_names(directory: Path, kind: str) -> tuple[str, ...]:
    """kind=skill 时，列出 ``skills/<name>/SKILL.md``。

    技能目录不存在或一份 SKILL.md 都没有，就是清单写错了——插件装进来
    却贡献不了任何东西，比报错更难查。
    """
    if kind != "skill":
        return ()
    root = directory / "skills"
    if not root.is_dir():
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "kind=skill 的插件必须带 skills/<name>/SKILL.md",
        )
    names: list[str] = []
    for child in sorted(root.iterdir()):
        if child.is_dir() and (child / "SKILL.md").is_file():
            names.append(child.name)
    if not names:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "kind=skill 的插件在 skills/ 下没有任何 SKILL.md",
        )
    return tuple(names)


def _read_hook_events(data: dict[str, Any], kind: str) -> tuple[str, ...]:
    """读 ``hooks`` 数组；只有 kind=hook 才有意义。缺省订阅全部事件。"""
    if kind != "hook":
        return ()
    raw = data.get("hooks")
    if raw is None:
        return HOOK_EVENTS
    if not isinstance(raw, list) or not raw:
        raise AppError(ErrorCode.VALIDATION_ERROR, "插件清单的 hooks 必须是非空数组")
    events: list[str] = []
    for item in raw:
        name = str(item or "").strip()
        if name not in HOOK_EVENTS:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                f"插件清单的 hooks 只能是 {'/'.join(HOOK_EVENTS)}：{name!r}",
            )
        if name not in events:
            events.append(name)
    return tuple(events)


def _build_spec(data: dict[str, Any], directory: Path) -> PluginSpec:
    """把清单原始数据校验成 PluginSpec，不合法就抛 AppError。"""
    if "env" in data:
        # 插件拿不到主进程的环境变量是刻意的安全边界。这里显式拒绝，
        # 而不是"悄悄忽略"——否则插件作者会以为它生效了。
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "插件清单不允许声明 env：插件进程拿不到主进程的环境变量",
        )

    # `id` 是 v2 的叫法，`name` 保留兼容。两个都写就必须一致——
    # 不一致时没有"以谁为准"的正确答案，只能拒绝。
    raw_id = str(data.get("id") or "").strip()
    raw_name = str(data.get("name") or "").strip()
    if raw_id and raw_name and raw_id != raw_name:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"插件清单的 id 与 name 不一致：{raw_id!r} != {raw_name!r}",
        )
    name = raw_id or raw_name
    if not PLUGIN_NAME_PATTERN.match(name):
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"插件名不合法（{PLUGIN_NAME_PATTERN.pattern}）：{name!r}",
        )

    kind = _read_kind(data.get("kind"))

    raw_version = str(data.get("version") or "").strip()
    if raw_version and not VERSION_PATTERN.match(raw_version):
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"插件版本必须是 X.Y.Z：{raw_version!r}",
        )
    version = raw_version or DEFAULT_VERSION

    description = str(data.get("description") or "")[:MAX_DESCRIPTION]

    schema = data.get("input_schema")
    if schema is None and kind == "tool":
        raise AppError(ErrorCode.VALIDATION_ERROR, "插件清单缺少 input_schema")
    if schema is None:
        schema = {"type": "object", "additionalProperties": False}
    if not isinstance(schema, dict):
        raise AppError(ErrorCode.VALIDATION_ERROR, "插件清单的 input_schema 必须是对象")
    assert_valid_schema(schema)

    permissions = data.get("permissions") or []
    if not isinstance(permissions, list) or not all(isinstance(item, str) for item in permissions):
        raise AppError(ErrorCode.VALIDATION_ERROR, "插件清单的 permissions 必须是字符串数组")

    try:
        timeout = float(data.get("timeout_seconds") or DEFAULT_TIMEOUT_SECONDS)
    except (TypeError, ValueError) as exc:
        raise AppError(ErrorCode.VALIDATION_ERROR, "插件清单的 timeout_seconds 不是数字") from exc
    if not 0 < timeout <= MAX_TIMEOUT_SECONDS:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"插件清单的 timeout_seconds 必须在 (0, {MAX_TIMEOUT_SECONDS:g}] 之间",
        )

    command = data.get("command")
    if kind == "tool":
        if (
            not isinstance(command, list)
            or not command
            or not all(isinstance(part, str) and part.strip() for part in command)
        ):
            raise AppError(ErrorCode.VALIDATION_ERROR, "插件清单的 command 必须是非空字符串数组")
        command = [part.strip() for part in command]
    else:
        # 技能/钩子插件不执行 command。写了也忽略，而不是报错——
        # 一个插件从 tool 改成 skill 时删漏一行不该让整份清单作废。
        command = []

    entry = ""
    if data.get("entry") is not None:
        safe_entry = _safe_relative_path(data.get("entry"))
        if safe_entry is None:
            raise AppError(ErrorCode.VALIDATION_ERROR, "插件清单的 entry 不是合法的相对路径")
        if not (directory / safe_entry).is_file():
            raise AppError(ErrorCode.VALIDATION_ERROR, f"插件清单的 entry 指向的文件不存在：{safe_entry}")
        entry = safe_entry
    elif kind == "hook":
        raise AppError(ErrorCode.VALIDATION_ERROR, "kind=hook 的插件必须在清单里用 entry 指定入口文件")

    ui_entry, renderer = _read_ui(data.get("ui"), directory, kind)
    apps = _read_apps(data.get("apps"), directory)

    config_fields = _read_config_fields(data.get("config_fields"))

    icon = str(data.get("icon") or "").strip()[:MAX_ICON_CHARS]
    group = str(data.get("group") or "").strip().lower().replace("_", "-")
    if group and not GROUP_PATTERN.match(group):
        raise AppError(ErrorCode.VALIDATION_ERROR, f"插件清单的 group 不合法（{GROUP_PATTERN.pattern}）")
    if kind == "tool" and ui_entry:
        # 自带前端的工具插件，返回值的 renderer 由前端包注册，后端不再白名单校验。
        renderer = ""

    return PluginSpec(
        name=name,
        description=description,
        version=version,
        input_schema=schema,
        permissions=[str(item) for item in permissions],
        timeout_seconds=timeout,
        read_only=bool(data.get("read_only") or False),
        requires_approval=bool(data.get("requires_approval") or False),
        command=command,
        directory=directory,
        renderer=renderer,
        kind=kind,
        icon=icon,
        group=group,
        config_fields=config_fields,
        ui_entry=ui_entry,
        entry=entry,
        skill_names=_read_skill_names(directory, kind),
        hook_events=_read_hook_events(data, kind),
        apps=apps,
    )


def _read_ui(ui: Any, directory: Path, kind: str) -> tuple[str, str]:
    """读清单里的 ``ui`` 段，返回 (自带前端入口, 内置渲染器)。

    写错的渲染器名**不废掉整个插件**——渲染器是展示层的事，
    工具能执行比画得好看重要。降级成默认渲染器并记一条日志，
    前端就会按 JSON 展示结果。``ui.entry`` 指错文件则是硬错误：
    那是插件自己声称「我有界面」，装上了却打不开，比没有界面更糟。
    """
    if ui is None:
        return "", ""
    if not isinstance(ui, dict):
        logger.warning("插件清单的 ui 必须是对象，已忽略")
        return "", ""

    ui_entry = ""
    if ui.get("entry") is not None:
        safe_entry = _safe_relative_path(ui.get("entry"))
        if safe_entry is None:
            raise AppError(ErrorCode.VALIDATION_ERROR, "插件清单的 ui.entry 不是合法的相对路径")
        # 静态资源只从插件目录的 `ui/` 子树出（见 api/v1/tools/plugin_ui.py）。
        # 允许清单指向别处等于让「有界面」变成「整个插件目录可下载」。
        if not safe_entry.startswith("ui/"):
            raise AppError(ErrorCode.VALIDATION_ERROR, "插件清单的 ui.entry 必须放在 ui/ 目录下")
        if not (directory / safe_entry).is_file():
            raise AppError(ErrorCode.VALIDATION_ERROR, f"插件清单的 ui.entry 指向的文件不存在：{safe_entry}")
        if kind != "tool":
            raise AppError(ErrorCode.VALIDATION_ERROR, "只有 kind=tool 的插件可以自带前端界面")
        ui_entry = safe_entry

    renderer = str(ui.get("renderer") or "").strip()
    if renderer and renderer not in PLUGIN_RENDERERS:
        logger.warning(
            "插件声明了未知的 ui.renderer，已降级为默认渲染器",
            extra={"fields": {"renderer": renderer, "supported": list(PLUGIN_RENDERERS)}},
        )
        renderer = ""
    return ui_entry, renderer


def _read_apps(raw: Any, directory: Path) -> tuple[PluginApp, ...]:
    """校验清单顶层的 ``apps``（侧栏应用）。

    只支持同源 ``esm``：入口必须在 ``ui/`` 子树下、文件存在且不超过 4 MB。
    ``iframe`` / 远程 URL 一律拒绝——那会绕过本仓的静态资源与鉴权边界。
    """
    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise AppError(ErrorCode.VALIDATION_ERROR, "插件清单的 apps 必须是数组")
    if len(raw) > MAX_APPS:
        raise AppError(ErrorCode.VALIDATION_ERROR, f"插件清单的 apps 最多 {MAX_APPS} 项")
    apps: list[PluginApp] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            raise AppError(ErrorCode.VALIDATION_ERROR, "apps 的每一项必须是对象")
        app_id = str(item.get("id") or "").strip()
        if not APP_ID_PATTERN.match(app_id):
            raise AppError(ErrorCode.VALIDATION_ERROR, f"app id 不合法：{app_id!r}")
        if app_id in seen:
            raise AppError(ErrorCode.VALIDATION_ERROR, f"app id 重复：{app_id}")
        seen.add(app_id)
        name = str(item.get("name") or app_id).strip()[:MAX_APP_NAME_CHARS]
        if not name:
            raise AppError(ErrorCode.VALIDATION_ERROR, f"app {app_id} 缺少 name")
        mode = str(item.get("mode") or "esm").strip().lower()
        if mode != "esm":
            raise AppError(ErrorCode.VALIDATION_ERROR, f"app {app_id} 不支持 {mode!r}；只支持同源 esm")
        entry = _safe_relative_path(item.get("entry"))
        if entry is None or not entry.startswith("ui/"):
            raise AppError(ErrorCode.VALIDATION_ERROR, f"app {app_id} 的 entry 必须在 ui/ 目录下")
        target = directory / entry
        if not target.is_file():
            raise AppError(ErrorCode.VALIDATION_ERROR, f"app {app_id} 的 entry 指向的文件不存在：{entry}")
        if target.stat().st_size > MAX_APP_ENTRY_BYTES:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                f"app {app_id} 的入口超过 {MAX_APP_ENTRY_BYTES // (1024 * 1024)} MB",
            )
        permission = str(item.get("permission") or READ).strip()
        if permission not in ALL_PERMISSIONS:
            raise AppError(ErrorCode.VALIDATION_ERROR, f"app {app_id} 的 permission 不合法：{permission!r}")
        labels: dict[str, str] = {}
        raw_labels = item.get("labels")
        if raw_labels is not None:
            if not isinstance(raw_labels, dict):
                raise AppError(ErrorCode.VALIDATION_ERROR, f"app {app_id} 的 labels 必须是对象")
            for locale, value in raw_labels.items():
                if not isinstance(locale, str) or not isinstance(value, str):
                    raise AppError(ErrorCode.VALIDATION_ERROR, f"app {app_id} 的 labels 必须是非空字符串映射")
                clean_locale, clean_value = locale.strip(), value.strip()[:MAX_APP_NAME_CHARS]
                if clean_locale and clean_value:
                    labels[clean_locale] = clean_value
        description = str(item.get("description") or "").strip()[:MAX_APP_DESCRIPTION_CHARS]
        icon = str(item.get("icon") or "").strip()[:MAX_APP_NAME_CHARS]
        raw_order = item.get("order", 100)
        order = raw_order if isinstance(raw_order, int) and not isinstance(raw_order, bool) else 100
        apps.append(
            PluginApp(
                app_id=app_id,
                name=name[:MAX_APP_NAME_CHARS],
                labels=labels,
                description=description,
                icon=icon,
                entry=entry[3:],
                permission=permission,
                order=order,
            )
        )
    apps.sort(key=lambda app: (app.order, app.app_id))
    return tuple(apps)


def _load_manifest(directory: Path) -> PluginSpec | None:
    """读一个插件目录的清单。坏插件返回 None——一个坏插件不该拖垮整个目录。"""
    manifest_path = directory / MANIFEST_FILENAME
    try:
        if manifest_path.stat().st_size > MAX_MANIFEST_BYTES:
            logger.warning("plugin manifest too large: %s", manifest_path)
            return None
        raw = manifest_path.read_text(encoding="utf-8")
    except OSError as exc:
        logger.warning("plugin manifest unreadable: %s (%s)", manifest_path, exc.strerror)
        return None

    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        logger.warning("plugin manifest is not valid JSON: %s (%s)", manifest_path, exc.msg)
        return None

    if not isinstance(data, dict):
        logger.warning("plugin manifest must be a JSON object: %s", manifest_path)
        return None

    try:
        return _build_spec(data, directory)
    except AppError as exc:
        logger.warning("plugin manifest rejected: %s (%s)", manifest_path, exc.message)
        return None


def load_plugin_spec(directory: Path) -> PluginSpec | None:
    """读一个插件目录的清单；坏插件返回 None。

    给市场模块用：市场条目也是「一个装着 plugin.json 的目录」，
    校验口径必须和插件目录**完全一致**，否则会出现「市场里能看见、
    装上却不被认」的条目。
    """
    return _load_manifest(directory)


def discover_plugins() -> list[PluginSpec]:
    """扫描插件目录，返回全部合法插件。

    **每次现扫**：插件目录很小（几十个子目录），扫盘是毫秒级；不缓存就不会
    有"改了插件文件但平台还认旧清单"的陈旧问题。代价是每个调用都要读一遍盘。
    """
    root = plugin_root()
    if not root.is_dir():
        return []

    specs: list[PluginSpec] = []
    seen: dict[str, Path] = {}
    for child in sorted(root.iterdir()):
        if not child.is_dir():
            continue
        spec = _load_manifest(child)
        if spec is None:
            continue
        if spec.name in seen:
            # 同名插件是配置错误：执行时要按名字找插件，两个都叫同一个名字就没有
            # 唯一答案。按目录序取第一个，并明确记一笔，不静默处理。
            logger.error(
                "duplicate plugin name %s in %s and %s; keeping %s",
                spec.name,
                seen[spec.name],
                child,
                seen[spec.name],
            )
            continue
        seen[spec.name] = child
        specs.append(spec)
    return specs


def find_plugin(name: str) -> PluginSpec | None:
    """按名字找插件。找不到返回 None——调用方负责报错。"""
    for spec in discover_plugins():
        if spec.name == name:
            return spec
    return None


def _looks_like_path(part: str) -> bool:
    return "/" in part or "\\" in part or part.startswith(".")


def _resolve_argv(spec: PluginSpec) -> list[str]:
    """argv[0] 若是路径就相对插件目录解析；其余参数靠 cwd 相对解析。"""
    argv = list(spec.command)
    if _looks_like_path(argv[0]):
        argv[0] = str((spec.directory / argv[0]).resolve())
    return argv


def _plugin_env() -> dict[str, str]:
    """插件子进程的环境变量。

    **刻意不传 os.environ**：插件因此拿不到数据库连接串、模型 API Key
    这些主进程里的敏感配置。只给运行程序必需的少数几个。
    """
    env = {
        "PATH": os.environ.get("PATH", ""),
        # 管道里的 Python 默认用系统代码页输出，Windows 上会把中文变成乱码；
        # 显式指定 UTF-8，避免插件返回值在解码时变成乱码。
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUNBUFFERED": "1",
    }
    if os.name == "nt":
        # Windows 上没有 SYSTEMROOT 很多东西起不来（socket 初始化会失败）。
        for key in ("SYSTEMROOT", "SystemRoot", "COMSPEC", "PATHEXT", "TEMP", "TMP"):
            value = os.environ.get(key)
            if value:
                env[key] = value
    return env


def _envelope(
    spec: PluginSpec,
    arguments: dict[str, Any],
    *,
    config: dict[str, Any] | None,
    agent_id: str | None,
) -> bytes:
    """一次调用写给插件 stdin 的 JSON。

    ``config`` 是**每 Agent 配置**（见 `plugin_config.py`），和模型可见的
    ``arguments`` 是两回事：配置由人在界面上填，模型看不到也改不了。
    老插件只读 ``arguments``，多出来的字段不影响它。
    """
    payload: dict[str, Any] = {
        "arguments": arguments,
        "config": dict(config or {}),
        "plugin": spec.name,
        "version": spec.version,
    }
    if agent_id:
        payload["agent_id"] = agent_id
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


def plugin_process_env() -> dict[str, str]:
    """插件子进程的环境变量。钩子运行时复用同一套白名单，别另开一条路。"""
    return _plugin_env()


async def _kill(process: asyncio.subprocess.Process) -> None:
    """超时后收掉插件进程，不留孤儿。"""
    try:
        process.kill()
    except ProcessLookupError:
        return
    try:
        await asyncio.wait_for(process.wait(), timeout=5)
    except TimeoutError:
        logger.warning("plugin process did not exit after kill")


async def run_plugin(
    spec: PluginSpec,
    arguments: dict[str, Any],
    *,
    timeout: float,
    config: dict[str, Any] | None = None,
    agent_id: str | None = None,
) -> dict[str, Any]:
    """执行一次插件调用，返回插件给出的结果对象。

    协议：stdin 收一行 JSON（``{"arguments": {...}, "config": {...}}``），
    stdout 回一行 JSON（``{"ok": true, "result": {...}}`` 或
    ``{"ok": false, "error": "..."}``）。
    """
    argv = _resolve_argv(spec)
    try:
        process = await asyncio.create_subprocess_exec(
            *argv,
            cwd=str(spec.directory),
            env=_plugin_env(),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except OSError as exc:
        raise AppError(
            ErrorCode.PLUGIN_ERROR,
            f"插件进程无法启动：{exc.strerror or exc}",
            status_code=500,
        ) from exc

    payload = _envelope(spec, arguments, config=config, agent_id=agent_id)
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(payload), timeout=timeout)
    except TimeoutError as exc:
        await _kill(process)
        raise AppError(
            ErrorCode.TOOL_TIMEOUT,
            f"插件执行超时（{timeout:g}s）",
            status_code=504,
        ) from exc

    stderr_text = stderr.decode("utf-8", errors="replace").strip()
    if process.returncode != 0:
        detail = stderr_text[:MAX_ERROR_CHARS]
        raise AppError(
            ErrorCode.PLUGIN_ERROR,
            f"插件退出码 {process.returncode}" + (f"：{detail}" if detail else ""),
            status_code=502,
        )

    return parse_plugin_result(stdout, stderr_text)


def parse_plugin_result(stdout: bytes, stderr_text: str) -> dict[str, Any]:
    limit = settings.plugin_max_output_bytes
    if len(stdout) > limit:
        raise AppError(
            ErrorCode.PLUGIN_ERROR,
            f"插件返回超过上限（{limit} 字节）",
            status_code=502,
        )

    text = stdout.decode("utf-8", errors="replace").strip()
    if not text:
        detail = stderr_text[:MAX_ERROR_CHARS]
        raise AppError(
            ErrorCode.PLUGIN_ERROR,
            "插件没有返回结果" + (f"：{detail}" if detail else ""),
            status_code=502,
        )

    lines = [line for line in text.splitlines() if line.strip()]
    if len(lines) != 1:
        raise AppError(
            ErrorCode.PLUGIN_ERROR,
            "插件 stdout 必须只有一行 JSON（日志请写 stderr）",
            status_code=502,
        )

    try:
        body = json.loads(lines[0])
    except json.JSONDecodeError as exc:
        raise AppError(
            ErrorCode.PLUGIN_ERROR,
            "插件返回的不是合法 JSON",
            status_code=502,
        ) from exc

    if not isinstance(body, dict):
        raise AppError(ErrorCode.PLUGIN_ERROR, "插件返回的 JSON 必须是对象", status_code=502)

    if body.get("ok") is not True:
        message = str(body.get("error") or "插件返回失败")
        raise AppError(
            ErrorCode.TOOL_EXECUTION_FAILED,
            f"插件返回错误：{message[:MAX_ERROR_CHARS]}",
            status_code=502,
        )

    result = body.get("result")
    if result is None:
        result = {}
    if not isinstance(result, dict):
        raise AppError(ErrorCode.PLUGIN_ERROR, "插件的 result 必须是 JSON 对象", status_code=502)
    return result

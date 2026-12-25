"""Prism 插件 v3 清单解析。

只做「把包描述成 PluginPackage」这件事：读 manifest.yaml、校验字段、读组件
描述文件。不启动进程，也不触碰数据库。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, NoReturn

import yaml

from app.core.errors import AppError, ErrorCode
from app.services.integrations import plugins as v2
from app.services.plugins.models import (
    GenericComponent,
    HookComponent,
    Permissions,
    PluginPackage,
    RuntimeSpec,
    ToolComponent,
)
from app.services.tooling.core.registry import assert_valid_schema

MANIFEST_FILENAME = "manifest.yaml"
API_VERSION = "prism.plugin/v3"
LEGACY_API_VERSION = "prism.plugin/v2"

MAX_MANIFEST_BYTES = 256 * 1024
MAX_DESCRIPTOR_BYTES = 256 * 1024
MAX_DESCRIPTION = 2000
MAX_TAGS = 20
MAX_TAG_CHARS = 64
MAX_COMPONENTS_PER_TYPE = 100
MAX_TIMEOUT_SECONDS = 60.0
MAX_HOOK_TIMEOUT_SECONDS = 5.0
MAX_IDLE_SECONDS = 24 * 60 * 60
MAX_MEMORY_MB = 1024 * 1024
MAX_PERMISSION_ITEMS = 100
MAX_PERMISSION_CHARS = 512

CLASS_NAME_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
ENTRYPOINT_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*$")

COMPONENT_SECTIONS = ("tools", "hooks", "skills", "apps", "models", "channels", "datasources", "triggers")
GENERIC_SECTIONS = {
    "models": "model",
    "channels": "channel",
    "datasources": "datasource",
    "triggers": "trigger",
}
HOOK_EVENTS = v2.HOOK_EVENTS


def _fail(message: str) -> NoReturn:
    raise AppError(ErrorCode.VALIDATION_ERROR, message)


def _read_yaml_file(path: Path, label: str, *, limit: int = MAX_DESCRIPTOR_BYTES) -> dict[str, Any]:
    try:
        if path.stat().st_size > limit:
            _fail(f"{label} 超过大小上限（{limit} 字节）")
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        _fail(f"{label} 无法读取：{exc.strerror or exc}")
        raise  # pragma: no cover - _fail 总是抛出

    try:
        data = yaml.safe_load(raw)
    except yaml.YAMLError as exc:
        _fail(f"{label} 不是合法 YAML：{exc}")
        raise  # pragma: no cover
    if not isinstance(data, dict):
        _fail(f"{label} 的根必须是对象")
    return data


def _localized(value: Any, field: str) -> dict[str, str]:
    if value is None:
        return {}
    if isinstance(value, str):
        text = value.strip()
        return {"en": text} if text else {}
    if not isinstance(value, dict):
        _fail(f"{field} 必须是字符串或 {{locale: string}} 对象")
    result: dict[str, str] = {}
    for locale, text in value.items():
        if not isinstance(locale, str) or not locale.strip():
            _fail(f"{field} 的 locale 必须是非空字符串")
        if not isinstance(text, str):
            _fail(f"{field}.{locale} 必须是字符串")
        result[locale.strip()] = text.strip()
    return result


def _string(value: Any, field: str, *, limit: int = MAX_DESCRIPTION, required: bool = False) -> str:
    if value is None:
        if required:
            _fail(f"缺少 {field}")
        return ""
    if not isinstance(value, str):
        _fail(f"{field} 必须是字符串")
    text = value.strip()
    if required and not text:
        _fail(f"缺少 {field}")
    if len(text) > limit:
        _fail(f"{field} 不能超过 {limit} 个字符")
    return text


def _parse_bool(value: Any, field: str, *, default: bool = False) -> bool:
    if value is None:
        return default
    if not isinstance(value, bool):
        _fail(f"{field} 必须是布尔值")
    return value


def _parse_timeout(value: Any, field: str, *, limit: float, default: float | None) -> float | None:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int | float):
        _fail(f"{field} 必须是数字")
    number = float(value)
    if not 0 < number <= limit:
        _fail(f"{field} 必须在 (0, {limit:g}] 之间")
    return number


def _parse_id(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        _fail(f"缺少 {field}")
    name = value.strip()
    if not v2.PLUGIN_NAME_PATTERN.match(name):
        _fail(f"{field} 不合法（{v2.PLUGIN_NAME_PATTERN.pattern}）：{name!r}")
    return name


def _parse_runtime(raw: Any, directory: Path) -> RuntimeSpec:
    if raw is None:
        data: dict[str, Any] = {}
    elif isinstance(raw, dict):
        data = raw
    else:
        _fail("runtime 必须是对象")

    language = _string(data.get("language"), "runtime.language", limit=32) or "python"
    if language != "python":
        _fail("runtime.language 目前只支持 python")

    python = _string(data.get("python"), "runtime.python", limit=100)
    entrypoint = _string(data.get("entrypoint"), "runtime.entrypoint", limit=200) or "main"
    if not ENTRYPOINT_PATTERN.match(entrypoint):
        _fail("runtime.entrypoint 必须是 Python 模块名，例如 main 或 my_plugin.main")

    module_path = directory.joinpath(*entrypoint.split("."))
    if not (module_path.with_suffix(".py").is_file() or (module_path / "__init__.py").is_file()):
        _fail(f"runtime.entrypoint 指向的模块不存在：{entrypoint}")

    timeout = _parse_timeout(
        data.get("timeout_seconds"),
        "runtime.timeout_seconds",
        limit=MAX_TIMEOUT_SECONDS,
        default=30.0,
    )
    idle_raw = data.get("idle_timeout_seconds", 300.0)
    if isinstance(idle_raw, bool) or not isinstance(idle_raw, int | float):
        _fail("runtime.idle_timeout_seconds 必须是数字")
    idle = float(idle_raw)
    if not 0 <= idle <= MAX_IDLE_SECONDS:
        _fail(f"runtime.idle_timeout_seconds 必须在 [0, {MAX_IDLE_SECONDS}] 之间")

    memory_raw = data.get("memory_mb", 0)
    if isinstance(memory_raw, bool) or not isinstance(memory_raw, int):
        _fail("runtime.memory_mb 必须是整数")
    if not 0 <= memory_raw <= MAX_MEMORY_MB:
        _fail(f"runtime.memory_mb 必须在 [0, {MAX_MEMORY_MB}] 之间")

    return RuntimeSpec(
        language=language,
        python=python,
        entrypoint=entrypoint,
        timeout_seconds=timeout if timeout is not None else 30.0,
        idle_timeout_seconds=idle,
        memory_mb=memory_raw,
    )


def _parse_permissions(raw: Any) -> Permissions:
    if raw is None:
        return Permissions()
    if not isinstance(raw, dict):
        _fail("permissions 必须是对象")
    unknown = set(raw) - {"network", "filesystem", "secrets"}
    if unknown:
        _fail(f"permissions 包含未知字段：{', '.join(sorted(str(item) for item in unknown))}")

    values: dict[str, tuple[str, ...]] = {}
    for key in ("network", "filesystem", "secrets"):
        items = raw.get(key) or []
        if not isinstance(items, list):
            _fail(f"permissions.{key} 必须是字符串数组")
        if len(items) > MAX_PERMISSION_ITEMS:
            _fail(f"permissions.{key} 最多 {MAX_PERMISSION_ITEMS} 项")
        parsed: list[str] = []
        for item in items:
            if not isinstance(item, str) or not item.strip():
                _fail(f"permissions.{key} 的每一项都必须是非空字符串")
            text = item.strip()
            if len(text) > MAX_PERMISSION_CHARS:
                _fail(f"permissions.{key} 的每一项不能超过 {MAX_PERMISSION_CHARS} 个字符")
            parsed.append(text)
        values[key] = tuple(parsed)
    return Permissions(
        network=values["network"],
        filesystem=values["filesystem"],
        secrets=values["secrets"],
    )


def _safe_path(value: Any, field: str) -> str:
    safe = v2._safe_relative_path(value)
    if safe is None:
        _fail(f"{field} 不是合法的相对路径")
    return safe


def _load_descriptor(item: Any, directory: Path, section: str) -> dict[str, Any]:
    if isinstance(item, dict):
        return item
    if not isinstance(item, str):
        _fail(f"components.{section} 的每一项必须是描述文件路径或对象")
    relative = _safe_path(item, f"components.{section}")
    path = directory / relative
    if not path.is_file():
        _fail(f"components.{section} 引用的组件描述不存在：{relative}")
    return _read_yaml_file(path, f"组件描述 {relative}")


def _load_schema(raw: Any, directory: Path, field: str) -> dict[str, Any]:
    if isinstance(raw, dict):
        schema = raw
    elif isinstance(raw, str):
        relative = _safe_path(raw, field)
        path = directory / relative
        if not path.is_file():
            _fail(f"{field} 引用的 Schema 文件不存在：{relative}")
        schema = _read_yaml_file(path, f"Schema {relative}")
    else:
        _fail(f"{field} 必须是 JSON Schema 对象或相对路径")
    assert_valid_schema(schema)
    return schema


def _parse_tool(data: Any, directory: Path, plugin_id: str) -> ToolComponent:
    if not isinstance(data, dict):
        _fail("工具组件必须是对象")
    component_id = _parse_id(data.get("id"), "工具组件的 id")
    full_name = f"{plugin_id}.{component_id}"
    if not v2.PLUGIN_NAME_PATTERN.match(full_name):
        _fail(f"工具名过长或不合法（{v2.PLUGIN_NAME_PATTERN.pattern}）：{full_name!r}")

    entry = _safe_path(data.get("entry"), f"工具 {component_id} 的 entry")
    if not (directory / entry).is_file():
        _fail(f"工具 {component_id} 的 entry 不存在：{entry}")

    class_name = _string(data.get("class"), f"工具 {component_id} 的 class", limit=200, required=True)
    if not CLASS_NAME_PATTERN.match(class_name):
        _fail(f"工具 {component_id} 的 class 不是合法类名：{class_name!r}")

    schema = _load_schema(data.get("input_schema"), directory, f"工具 {component_id} 的 input_schema")
    ui_entry, renderer = v2._read_ui(data.get("ui"), directory, "tool")

    return ToolComponent(
        id=component_id,
        name=_localized(data.get("name"), f"工具 {component_id} 的 name") or {"en": component_id},
        description=_string(data.get("description"), f"工具 {component_id} 的 description"),
        entry=entry,
        class_name=class_name,
        input_schema=schema,
        read_only=_parse_bool(data.get("read_only"), f"工具 {component_id} 的 read_only"),
        requires_approval=_parse_bool(
            data.get("requires_approval"),
            f"工具 {component_id} 的 requires_approval",
        ),
        timeout_seconds=_parse_timeout(
            data.get("timeout_seconds"),
            f"工具 {component_id} 的 timeout_seconds",
            limit=MAX_TIMEOUT_SECONDS,
            default=None,
        ),
        config_fields=v2._read_config_fields(data.get("config_fields")),
        renderer=renderer,
        ui_entry=ui_entry,
        raw=data,
    )


def _parse_hook(data: Any, directory: Path) -> HookComponent:
    if not isinstance(data, dict):
        _fail("钩子组件必须是对象")
    component_id = _parse_id(data.get("id"), "钩子组件的 id")

    entry = _safe_path(data.get("entry"), f"钩子 {component_id} 的 entry")
    if not (directory / entry).is_file():
        _fail(f"钩子 {component_id} 的 entry 不存在：{entry}")

    class_name = _string(data.get("class"), f"钩子 {component_id} 的 class", limit=200, required=True)
    if not CLASS_NAME_PATTERN.match(class_name):
        _fail(f"钩子 {component_id} 的 class 不是合法类名：{class_name!r}")

    raw_events = data.get("events")
    if raw_events is None:
        events: tuple[str, ...] = HOOK_EVENTS
    else:
        if not isinstance(raw_events, list) or not raw_events:
            _fail(f"钩子 {component_id} 的 events 必须是非空数组")
        parsed: list[str] = []
        for item in raw_events:
            if not isinstance(item, str) or item not in HOOK_EVENTS:
                _fail(f"钩子 {component_id} 的 events 只能是 {'/'.join(HOOK_EVENTS)}")
            if item not in parsed:
                parsed.append(item)
        events = tuple(parsed)

    return HookComponent(
        id=component_id,
        entry=entry,
        class_name=class_name,
        events=events,
        timeout_seconds=_parse_timeout(
            data.get("timeout_seconds"),
            f"钩子 {component_id} 的 timeout_seconds",
            limit=MAX_HOOK_TIMEOUT_SECONDS,
            default=None,
        ),
        config_fields=v2._read_config_fields(data.get("config_fields")),
        raw=data,
    )


def _parse_generic(data: Any, directory: Path, component_type: str) -> GenericComponent:
    if not isinstance(data, dict):
        _fail(f"{component_type} 组件必须是对象")
    component_id = _parse_id(data.get("id"), f"{component_type} 组件的 id")
    entry = ""
    if data.get("entry") is not None:
        entry = _safe_path(data.get("entry"), f"{component_type} {component_id} 的 entry")
        if not (directory / entry).is_file():
            _fail(f"{component_type} {component_id} 的 entry 不存在：{entry}")
    class_name = _string(data.get("class"), f"{component_type} {component_id} 的 class", limit=200)
    if class_name and not CLASS_NAME_PATTERN.match(class_name):
        _fail(f"{component_type} {component_id} 的 class 不是合法类名：{class_name!r}")
    return GenericComponent(
        type=component_type,
        id=component_id,
        name=_localized(data.get("name"), f"{component_type} {component_id} 的 name") or {"en": component_id},
        description=_string(data.get("description"), f"{component_type} {component_id} 的 description"),
        entry=entry,
        class_name=class_name,
        raw=data,
    )


def _parse_skills(raw: Any, directory: Path) -> tuple[str, tuple[str, ...]]:
    if raw is None:
        return "", ()
    if not isinstance(raw, str):
        _fail("components.skills 必须是相对路径字符串")
    path = _safe_path(raw, "components.skills")
    root = directory / path
    if not root.is_dir():
        _fail(f"components.skills 指向的目录不存在：{path}")
    names: list[str] = []
    for child in sorted(root.iterdir()):
        if child.is_dir() and (child / "SKILL.md").is_file():
            names.append(child.name)
    if not names:
        _fail("components.skills 目录下没有任何 SKILL.md")
    return path, tuple(names)


def _parse_tools(items: Any, directory: Path, plugin_id: str) -> tuple[ToolComponent, ...]:
    if items is None:
        return ()
    if not isinstance(items, list):
        _fail("components.tools 必须是数组")
    if len(items) > MAX_COMPONENTS_PER_TYPE:
        _fail(f"components.tools 最多 {MAX_COMPONENTS_PER_TYPE} 项")
    tools: list[ToolComponent] = []
    seen: set[str] = set()
    for item in items:
        tool = _parse_tool(_load_descriptor(item, directory, "tools"), directory, plugin_id)
        if tool.id in seen:
            _fail(f"工具组件 id 重复：{tool.id}")
        seen.add(tool.id)
        tools.append(tool)
    return tuple(tools)


def _parse_hooks(items: Any, directory: Path) -> tuple[HookComponent, ...]:
    if items is None:
        return ()
    if not isinstance(items, list):
        _fail("components.hooks 必须是数组")
    if len(items) > MAX_COMPONENTS_PER_TYPE:
        _fail(f"components.hooks 最多 {MAX_COMPONENTS_PER_TYPE} 项")
    hooks: list[HookComponent] = []
    seen: set[str] = set()
    for item in items:
        hook = _parse_hook(_load_descriptor(item, directory, "hooks"), directory)
        if hook.id in seen:
            _fail(f"钩子组件 id 重复：{hook.id}")
        seen.add(hook.id)
        hooks.append(hook)
    return tuple(hooks)


def _parse_apps(items: Any, directory: Path) -> tuple[v2.PluginApp, ...]:
    """v3 的 apps 复用 v2 的侧栏应用模型：同源 ESM、入口限定在 ui/ 子树。"""
    if items is None:
        return ()
    if not isinstance(items, list):
        _fail("components.apps 必须是数组")
    docs = [_load_descriptor(item, directory, "apps") for item in items]
    return v2._read_apps(docs, directory)


def _parse_generic_section(
    items: Any,
    directory: Path,
    section: str,
    component_type: str,
) -> tuple[GenericComponent, ...]:
    if items is None:
        return ()
    if not isinstance(items, list):
        _fail(f"components.{section} 必须是数组")
    if len(items) > MAX_COMPONENTS_PER_TYPE:
        _fail(f"components.{section} 最多 {MAX_COMPONENTS_PER_TYPE} 项")
    components: list[GenericComponent] = []
    seen: set[str] = set()
    for item in items:
        component = _parse_generic(_load_descriptor(item, directory, section), directory, component_type)
        if component.id in seen:
            _fail(f"{component_type} 组件 id 重复：{component.id}")
        seen.add(component.id)
        components.append(component)
    return tuple(components)


def build_package(data: dict[str, Any], directory: Path) -> PluginPackage:
    """把 manifest 原始对象校验成 PluginPackage。"""
    api_version = _string(data.get("apiVersion"), "apiVersion", limit=64, required=True)
    if api_version != API_VERSION:
        _fail(f"不支持的 apiVersion：{api_version!r}（当前为 {API_VERSION}）")

    plugin_id = _parse_id(data.get("id"), "插件 id")
    if directory.name != plugin_id:
        _fail(f"插件目录名必须与 id 一致：目录 {directory.name!r} != id {plugin_id!r}")

    version = _string(data.get("version"), "version", limit=32, required=True)
    if not v2.VERSION_PATTERN.match(version):
        _fail(f"插件版本必须是 X.Y.Z：{version!r}")

    name = _localized(data.get("name"), "name") or {"en": plugin_id}
    description = _string(data.get("description"), "description")[:MAX_DESCRIPTION]

    author_raw = data.get("author")
    if author_raw is None:
        author_name, author_homepage = "", ""
    elif isinstance(author_raw, str):
        author_name, author_homepage = author_raw[:200], ""
    elif isinstance(author_raw, dict):
        author_name = _string(author_raw.get("name"), "author.name", limit=200)
        author_homepage = _string(author_raw.get("homepage"), "author.homepage", limit=500)
    else:
        _fail("author 必须是字符串或 {name, homepage} 对象")
        author_name, author_homepage = "", ""  # pragma: no cover

    tags_raw = data.get("tags") or []
    if not isinstance(tags_raw, list):
        _fail("tags 必须是字符串数组")
    if len(tags_raw) > MAX_TAGS:
        _fail(f"tags 最多 {MAX_TAGS} 项")
    tags: list[str] = []
    for tag in tags_raw:
        if not isinstance(tag, str) or not tag.strip():
            _fail("tags 的每一项都必须是非空字符串")
        text = tag.strip()
        if len(text) > MAX_TAG_CHARS:
            _fail(f"tags 的每一项不能超过 {MAX_TAG_CHARS} 个字符")
        tags.append(text)

    group = _string(data.get("group"), "group", limit=64).lower().replace("_", "-")
    if group and not v2.GROUP_PATTERN.match(group):
        _fail(f"group 不合法（{v2.GROUP_PATTERN.pattern}）")

    runtime = _parse_runtime(data.get("runtime"), directory)
    permissions = _parse_permissions(data.get("permissions"))

    requirements = ""
    if data.get("requirements") is not None:
        requirements = _safe_path(data.get("requirements"), "requirements")
        if not (directory / requirements).is_file():
            _fail(f"requirements 指向的文件不存在：{requirements}")
    elif (directory / "requirements.txt").is_file():
        requirements = "requirements.txt"

    components = data.get("components")
    if not isinstance(components, dict):
        _fail("缺少 components 对象")
    unknown = set(components) - set(COMPONENT_SECTIONS)
    if unknown:
        _fail(f"components 包含未知字段：{', '.join(sorted(str(item) for item in unknown))}")

    tools = _parse_tools(components.get("tools"), directory, plugin_id)
    hooks = _parse_hooks(components.get("hooks"), directory)
    skill_path, skill_names = _parse_skills(components.get("skills"), directory)
    apps = _parse_apps(components.get("apps"), directory)

    other: list[GenericComponent] = []
    for section, component_type in GENERIC_SECTIONS.items():
        other.extend(_parse_generic_section(components.get(section), directory, section, component_type))

    if not (tools or hooks or skill_names or other or apps):
        _fail("插件至少要声明一种组件")

    return PluginPackage(
        api_version=api_version,
        id=plugin_id,
        version=version,
        name=name,
        description=description,
        author_name=author_name,
        author_homepage=author_homepage,
        license=_string(data.get("license"), "license", limit=100),
        icon=_string(data.get("icon"), "icon", limit=2048),
        tags=tuple(tags),
        group=group,
        runtime=runtime,
        permissions=permissions,
        requirements=requirements,
        tools=tools,
        hooks=hooks,
        skill_names=skill_names,
        skill_path=skill_path,
        other_components=tuple(other),
        apps=apps,
        directory=directory,
        legacy=False,
        raw=data,
    )


def load_manifest(directory: Path) -> PluginPackage:
    """读并校验一个 v3 插件目录的 manifest.yaml。不合法时抛 AppError。"""
    path = directory / MANIFEST_FILENAME
    if not path.is_file():
        _fail(f"缺少 {MANIFEST_FILENAME}")
    data = _read_yaml_file(path, MANIFEST_FILENAME, limit=MAX_MANIFEST_BYTES)
    return build_package(data, directory)


def is_v3_directory(directory: Path) -> bool:
    return (directory / MANIFEST_FILENAME).is_file()

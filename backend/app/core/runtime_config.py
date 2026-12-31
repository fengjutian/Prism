"""租户级运行时配置的**读取层**：白名单、优先级、缓存与失效。

## 分层：三个来源，自上而下

1. **显式环境变量 / `.env`**（`Settings` 里运维显式写过的字段）——**优先级最高**。
   运维的最终控制权：界面改的值盖不过环境变量。
2. **租户级覆盖**（`runtime_settings` 表，界面可改）——**热生效**，不必重启。
3. **`Settings` 的默认值**（pydantic 字段默认值）。

「显式」二字是关键：只用了 pydantic 默认值的字段**不算**环境变量覆盖，
否则界面上的租户级配置永远不生效（每个字段都有默认值）。

## 为什么不是「把 os.environ 变成可写的」

仓库里那十来处 `os.environ` / `os.getenv` 是**子进程隔离的安全边界**
（`services/integrations/plugins.py`、`services/integrations/mcp_client.py` 让插件与 MCP 子进程拿不到宿主的
数据库连接串与模型密钥），不是配置读点。真正的配置读点是 pydantic 的 `Settings`。
把隔离边界改成可写的，等于把宿主凭据交给第三方进程。

## 为什么不改 `Settings`

`Settings` 是 **import 时加载一次**的**全局单例**，而且是**跨租户**的：
它描述的是「这台机器 / 这个部署」的配置。租户级覆盖是**每个租户一份**的，
两者语义不同，硬塞进同一个对象既做不到租户隔离，也做不到热生效。
所以这里另起一层读取层，`Settings` 一行不改。

## 开关

`settings.runtime_settings_enabled`（默认关）。关着时本模块的所有读取
**逐字节等价于**直接读 `Settings`——不查库、不解密、不进缓存。
"""

from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass
from functools import partial
from importlib import import_module
from typing import Any

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.tenancy import current_tenant

_load_runtime_settings = partial(import_module, "app.services.operations.runtime_settings")
_load_session = partial(import_module, "app.db.session")

# ---------------------------------------------------------------------------
# 来源标记
# ---------------------------------------------------------------------------

# 运维显式设置的环境变量 / .env
SOURCE_ENV = "env"
# 租户级覆盖（界面上改的）
SOURCE_TENANT = "tenant"
# `Settings` 的默认值
SOURCE_DEFAULT = "default"


@dataclass(frozen=True)
class SettingSpec:
    """白名单里一个可配置的键。

    只收**行为参数**：能改变平台行为的数值/开关。
    **凭据类键不进白名单**——它们归 Secret 与供应商目录管，
    走这条路等于给界面开了一条「绕过 Secret 治理」的后门。
    """

    key: str
    value_type: str  # int / float / bool / str
    label: str
    description: str
    minimum: float | None = None
    maximum: float | None = None
    # 字符串枚举的闭集：非空时只接受列出的值（数据分级这类有序枚举需要它，
    # 否则一个手滑的 "L9" 会存进去，之后所有判定都悄悄回落到默认值）。
    choices: tuple[str, ...] | None = None


# 白名单：只开放明确列出的键。
# 每一项都必须能在 `Settings` 里找到同名字段——没有同名字段就没有
# 「环境变量 / 默认值」这一层，白名单也就没有意义。
WHITELIST: dict[str, SettingSpec] = {
    spec.key: spec
    for spec in (
        *(
            SettingSpec(
                key=key,
                value_type="str",
                label=label,
                description="primary / backup / auto",
                choices=("primary", "backup", "auto"),
            )
            for key, label in (("voice_stt_route", "STT"), ("voice_tts_route", "TTS"))
        ),
        SettingSpec(
            key="context_max_chars",
            value_type="int",
            label="上下文预算（字符）",
            description="单次请求可装入上下文的字符预算，超出则丢弃最旧的历史消息。",
            minimum=1_000,
            maximum=2_000_000,
        ),
        SettingSpec(
            key="agent_system_prompt_max_chars",
            value_type="int",
            label="System Prompt 上限（字符）",
            description="Agent system prompt 的字符上限。",
            minimum=200,
            maximum=2_000_000,
        ),
        SettingSpec(
            key="max_tool_iterations",
            value_type="int",
            label="最大工具轮次",
            description=(
                "一次 Agent 运行内允许的最大工具调用轮次，防止无限循环。"
                "探索型任务（复刻网站、跨文件重构）建议 20 以上；"
                "长任务（批量抓取、多文件落地）可放到几百至两千轮。"
                "注意：每轮都会把整段上下文重新计入「单次运行 token 预算」，"
                "调大轮次时要把预算一起调大，否则会在预算上先停。"
            ),
            minimum=1,
            maximum=2_000,
        ),
        SettingSpec(
            key="max_run_seconds",
            value_type="float",
            label="单次运行时长上限（秒）",
            description=(
                "一次运行最多跑多久（墙钟）。0 表示关闭。"
                "达到上限时用已有回答收尾，不算失败，并写一条 run.limit_reached 审计事件。"
            ),
            minimum=0.0,
            maximum=86_400.0,
        ),
        SettingSpec(
            key="max_tool_calls_per_run",
            value_type="int",
            label="单次运行工具调用次数上限",
            description=(
                "一次运行内真正执行的工具调用次数上限（与「轮次」不同：一轮可以调多个工具）。"
                "0 表示关闭。超出的调用不执行，但会回一条错误结果给模型以保持消息成对。"
            ),
            minimum=0,
            maximum=10_000,
        ),
        SettingSpec(
            key="max_repeated_tool_calls",
            value_type="int",
            label="连续重复工具调用上限",
            description=(
                "同一个工具、同一组参数连续出现的次数上限。0 表示关闭。"
                "超限时不再执行工具，本次运行提前结束，避免模型原地打转持续消耗配额。"
            ),
            minimum=0,
            maximum=10_000,
        ),
        SettingSpec(
            key="model_max_output_tokens",
            value_type="int",
            label="单次输出 token 上界",
            description="单次回复的输出 token 上界，用于预估准入门槛。",
            minimum=1,
            maximum=200_000,
        ),
        SettingSpec(
            key="max_tokens_per_run",
            value_type="int",
            label="单次运行 token 预算",
            description="单次运行的 token 预算（保险丝）。0 表示关闭。",
            minimum=0,
            maximum=100_000_000,
        ),
        SettingSpec(
            key="model_timeout_seconds",
            value_type="float",
            label="模型调用超时（秒）",
            description="模型调用超时；上游自己配了超时时取较小值。",
            minimum=1.0,
            maximum=600.0,
        ),
        SettingSpec(
            key="model_idle_timeout_seconds",
            value_type="float",
            label="模型流空闲超时（秒）",
            description="模型响应流中相邻两个事件之间允许的最长等待时间；持续有 token 返回时不会触发。",
            minimum=1.0,
            maximum=600.0,
        ),
        SettingSpec(
            key="knowledge_top_k",
            value_type="int",
            label="知识库召回条数",
            description="知识检索默认召回多少条。",
            minimum=1,
            maximum=100,
        ),
        SettingSpec(
            key="knowledge_onnx_model_name",
            value_type="str",
            label="ONNX 嵌入模型",
            description=(
                "按目录名选一个 ONNX 模型（目录结构见 onnx_catalog.py）。"
                "留空 = 用显式路径；换模型会改变向量空间，需要重建知识库索引。"
            ),
        ),
        SettingSpec(
            key="context_summary_trigger_ratio",
            value_type="float",
            label="摘要触发比例",
            description="上下文占用超过预算的这个比例时触发摘要，也用作工具循环周期性压缩的软预算。",
            minimum=0.1,
            maximum=1.0,
        ),
        SettingSpec(
            key="context_compact_interval_turns",
            value_type="int",
            label="工具循环压缩间隔（轮）",
            description="每隔多少轮工具循环检查一次软预算并压缩上下文；0 = 关闭。",
            minimum=0,
            maximum=100,
        ),
        SettingSpec(
            key="context_summary_keep_messages",
            value_type="int",
            label="摘要后保留条数",
            description="摘要之后额外保留多少条最近的消息。",
            minimum=0,
            maximum=100,
        ),
        SettingSpec(
            key="memory_inject_limit",
            value_type="int",
            label="长期记忆注入条数",
            description="每次运行按相关度注入多少条长期记忆。",
            minimum=0,
            maximum=100,
        ),
        SettingSpec(
            key="memory_capture_enabled",
            value_type="bool",
            label="捕获对话到长期记忆",
            description="每轮对话结束把原文写成记忆证据（L0）。开启前请确认脱敏与保留策略。",
        ),
        SettingSpec(
            key="memory_extract_enabled",
            value_type="bool",
            label="后台提炼长期记忆",
            description="按会话增量把证据提炼成候选（L1）与事实（L2），会消耗模型调用。",
        ),
        SettingSpec(
            key="memory_extract_model",
            value_type="str",
            label="记忆提炼模型",
            description="留空表示用 Agent 自己的模型。",
        ),
        SettingSpec(
            key="tool_result_offload_chars",
            value_type="int",
            label="工具结果旁路阈值（字符）",
            description="工具结果超过这个长度就不进模型上下文，只给引用。",
            minimum=0,
            maximum=200_000,
        ),
        SettingSpec(
            key="skill_max_chars",
            value_type="int",
            label="技能注入上限（字符）",
            description="注入 system prompt 的技能内容字符上限。",
            minimum=0,
            maximum=200_000,
        ),
        SettingSpec(
            key="cron_tick_seconds",
            value_type="float",
            label="定时任务轮询间隔（秒）",
            description="定时任务的轮询间隔。调度循环是进程级的，"
            "边界说明见 docs/features/operations/runtime-settings.md。",
            minimum=1.0,
            maximum=3_600.0,
        ),
        SettingSpec(
            key="sensitivity_enabled",
            value_type="bool",
            label="数据分级管控",
            description="开启后，资源的数据级别参与外发、授权与审计判定；关闭时按 L1 处理，行为与未引入分级一致。",
        ),
        SettingSpec(
            key="default_sensitivity",
            value_type="str",
            label="默认数据级别",
            description="没有显式打标的资源按这个级别处理。",
            choices=("L1", "L2", "L3", "L4"),
        ),
        SettingSpec(
            key="sensitivity_l4_download",
            value_type="bool",
            label="允许下载绝密（L4）产物",
            description="默认关。打开后 L4 产物可以下载到本地；平台内预览不受影响。",
        ),
        # ---- 联网检索：把「改 .env 重启」变成界面可配 ----
        SettingSpec(
            key="web_search_provider",
            value_type="str",
            label="搜索服务提供方",
            description=(
                "可填 tavily / serper / bocha，留空表示不启用联网检索。"
                "密钥不放这里：去「密钥」页新建名为 WEB_SEARCH_API_KEY 的 Secret，"
                "保存后 web_search 会自动出现在工具列表里。"
            ),
            choices=("tavily", "serper", "bocha"),
        ),
        SettingSpec(
            key="web_search_endpoint",
            value_type="str",
            label="搜索服务地址（可选）",
            description="留空用该 provider 的默认地址；走自建网关时填完整 https 地址。",
        ),
        # ---- 工具开关：这些工具默认不注册，打开即生效（不用重启） ----
        SettingSpec(
            key="browser_enabled",
            value_type="bool",
            label="浏览器自动化（browser.*）",
            description=(
                "打开后注册 15 个 browser.* 工具（需要服务端已安装 octop-browser，本机已装）。"
                "注册不等于可用：策略仍然 deny-by-default，要给 Agent 写 allow 规则。"
            ),
        ),
        SettingSpec(
            key="skill_manager_tools_enabled",
            value_type="bool",
            label="技能管理工具（skill.*）",
            description=(
                "打开后注册 skill.list / search / inspect / install / remove。"
                "这组工具会访问外网并写数据库，默认关。"
            ),
        ),
    )
}


@dataclass(frozen=True)
class ResolvedSetting:
    """一次解析的结果：值 + 它是从哪来的。"""

    key: str
    value: Any
    source: str


# ---------------------------------------------------------------------------
# 开关与白名单校验
# ---------------------------------------------------------------------------


def enabled() -> bool:
    """运行时配置管理是否开启（默认关）。"""
    return bool(settings.runtime_settings_enabled)


def is_allowed(key: str) -> bool:
    return key in WHITELIST


def require_allowed(key: str) -> SettingSpec:
    """白名单外的键一律 422。

    不在白名单意味着「这个键不该由界面控制」：可能是凭据（该走 Secret），
    也可能是进程级参数（租户级覆盖对它没有意义）。
    """
    spec = WHITELIST.get(key)
    if spec is None:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"运行时配置键 {key!r} 不在白名单内（只开放明确列出的行为参数）",
            status_code=422,
        )
    return spec


def coerce(spec: SettingSpec, value: Any) -> Any:
    """把界面传来的值转成 `Settings` 里同名字段的类型，并检查取值范围。

    类型必须严格匹配：整数位收到 `"64000"`、布尔位收到 `1`，都会被拒——
    存进去的值类型与 `Settings` 字段不一致，读层还得再做一次猜测。
    """
    if spec.value_type == "int":
        # bool 是 int 的子类，必须单独排除：True 不该被当成 1 存进去。
        if isinstance(value, bool) or not isinstance(value, int):
            raise _type_error(spec, "整数")
        typed: Any = value
    elif spec.value_type == "float":
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise _type_error(spec, "小数")
        typed = float(value)
    elif spec.value_type == "bool":
        if not isinstance(value, bool):
            raise _type_error(spec, "布尔值")
        typed = value
    else:
        if not isinstance(value, str):
            raise _type_error(spec, "字符串")
        typed = value
        if spec.choices is not None and typed not in spec.choices:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                f"运行时配置 {spec.key} 只接受 {' / '.join(spec.choices)}",
                status_code=422,
            )

    if isinstance(typed, int | float) and not isinstance(typed, bool):
        if spec.minimum is not None and typed < spec.minimum:
            raise _range_error(spec, f"不能小于 {spec.minimum:g}")
        if spec.maximum is not None and typed > spec.maximum:
            raise _range_error(spec, f"不能大于 {spec.maximum:g}")
    return typed


def _type_error(spec: SettingSpec, expected: str) -> AppError:
    return AppError(
        ErrorCode.VALIDATION_ERROR,
        f"运行时配置 {spec.key} 需要{expected}",
        status_code=422,
    )


def _range_error(spec: SettingSpec, bound: str) -> AppError:
    return AppError(
        ErrorCode.VALIDATION_ERROR,
        f"运行时配置 {spec.key} 的取值{bound}",
        status_code=422,
    )


# ---------------------------------------------------------------------------
# 环境变量层
# ---------------------------------------------------------------------------

# `Settings` 是 import 时加载一次的快照：它**构造时**哪些字段来自环境变量 / `.env`，
# 那就是「运维显式设置过」的名单。这份名单在导入时冻结——
# 运行期给 `settings` 赋值也会被 pydantic 记进 `model_fields_set`，
# 拿它当判据会把「运行期改过一次」误当成「运维在环境变量里钉死了」。
_ENV_EXPLICIT_KEYS = frozenset(settings.model_fields_set)


def settings_value(key: str) -> Any:
    """`Settings` 里的值（环境变量 / .env / 默认值，三者已被 pydantic 合成一个）。

    必须走 `settings.raw`（底层那个 `Settings` 实例）而不是代理本身：
    代理会把这个键**再次**交给读取层解析，
    于是形成 代理 → get_setting → resolve → settings_value → 代理 的无限递归。
    这一层要的就是「环境变量 / 默认值」，本来就该绕过租户层。
    """
    return getattr(settings.raw, key)


def env_explicit(key: str) -> bool:
    """运维是否**显式**设置过这个键（环境变量 / `.env`）。

    判据是**构造 `Settings` 时**哪些字段来自环境变量 / `.env`——
    那份名单在导入时冻结（`_ENV_EXPLICIT_KEYS`）。

    为什么不能直接读 `settings.model_fields_set`：给 `settings` 赋一次值，
    pydantic 也会把字段名记进那个集合。仓库里不少测试用
    `monkeypatch.setattr(settings, "context_max_chars", ...)` 临时改配置，
    赋值会被还原，**字段名却会永久留下**——用它做判据，
    「测试里临时改过一次」会被误当成「运维在环境变量里钉死了这个键」，
    租户级覆盖就再也生效不了。

    运行期才放进 `os.environ` 的变量（少见）也算显式设置。
    """
    if key in _ENV_EXPLICIT_KEYS:
        return True
    return key.upper() in os.environ


# ---------------------------------------------------------------------------
# 缓存
#
# 只缓存**租户级覆盖的数据库读**（唯一昂贵的一步）。
# 环境变量层与默认值层每次都重新判断：环境变量随时可能被改，
# 而它一旦被显式设置就该立刻压过租户级覆盖，不能被缓存挡住。
#
# 缓存按租户分区：(tenant_id, key)。改值时按租户失效。
# ---------------------------------------------------------------------------

_CACHE_TTL_SECONDS = 5.0
_CACHE: dict[tuple[str, str], tuple[Any, float]] = {}
_CACHE_LOCK = threading.Lock()

# 哨兵：这个租户没有覆盖值
MISSING = object()


def invalidate_tenant(tenant_id: str) -> None:
    """某个租户的覆盖值改了：把它整租户的缓存清掉。"""
    with _CACHE_LOCK:
        for cache_key in [key for key in _CACHE if key[0] == tenant_id]:
            _CACHE.pop(cache_key, None)


def clear_cache() -> None:
    """清空全部缓存（开关切换、配置重载等场景）。"""
    with _CACHE_LOCK:
        _CACHE.clear()


def _load_tenant_values(tenant_id: str, keys: list[str], db: Any) -> dict[str, Any]:
    """读一批键的租户级覆盖值；没有覆盖的键不出现。

    一次数据库查询读回整个租户的配置行，缓存按键写入——
    缓存里存的可能是 `MISSING`（这个租户没有覆盖），那样就不用再查一次。
    """
    # 跨租户不读也不缓存：否则「别的租户没有覆盖」会被缓存下来，
    # 等上下文切到那个租户时，它真正的值就被挡住了。
    if tenant_id != current_tenant() or not keys:
        return {}
    now = time.monotonic()
    values: dict[str, Any] = {}
    pending: list[str] = []
    with _CACHE_LOCK:
        for key in keys:
            entry = _CACHE.get((tenant_id, key))
            if entry is not None and entry[1] > now:
                if entry[0] is not MISSING:
                    values[key] = entry[0]
            else:
                pending.append(key)
    if not pending:
        return values

    loaded = _read_tenant_values(tenant_id, pending, db)
    with _CACHE_LOCK:
        expires = time.monotonic() + _CACHE_TTL_SECONDS
        for key in pending:
            value = loaded.get(key, MISSING)
            _CACHE[(tenant_id, key)] = (value, expires)
            if value is not MISSING:
                values[key] = value
    return values


# ---------------------------------------------------------------------------
# 解析
# ---------------------------------------------------------------------------


def _read_tenant_values(tenant_id: str, keys: list[str], db: Any) -> dict[str, Any]:
    """从库里读某个租户在若干键上的覆盖值。

    **跨租户一律按「没有覆盖」处理**：租户隔离是硬要求，
    读取层不提供跨租户读的能力。要读别的租户，先把租户上下文切过去。
    """
    if tenant_id != current_tenant() or not keys:
        return {}
    # 延迟导入：core 层不直接依赖 models / services，避免循环导入。
    read_tenant_values = _load_runtime_settings().read_tenant_values

    if db is not None:
        return read_tenant_values(db, keys)
    SessionLocal = _load_session().SessionLocal

    with SessionLocal() as session:
        return read_tenant_values(session, keys)


def resolve(
    key: str,
    tenant_id: str | None = None,
    *,
    db: Any = None,
) -> ResolvedSetting:
    """解析一个白名单键的生效值，并说明它来自哪一层。"""
    require_allowed(key)
    scope = tenant_id or current_tenant()

    # 开关关闭：逐字节等价于直接读 Settings——不查库、不解密、不进缓存。
    if not enabled():
        source = SOURCE_ENV if env_explicit(key) else SOURCE_DEFAULT
        return ResolvedSetting(key=key, value=settings_value(key), source=source)

    # 1) 显式环境变量优先：运维的最终控制权。
    if env_explicit(key):
        return ResolvedSetting(key=key, value=settings_value(key), source=SOURCE_ENV)

    # 2) 租户级覆盖（界面改的），命中即热生效。
    stored = _load_tenant_values(scope, [key], db).get(key, MISSING)
    if stored is not MISSING:
        return ResolvedSetting(key=key, value=stored, source=SOURCE_TENANT)

    # 3) Settings 的默认值。
    return ResolvedSetting(key=key, value=settings_value(key), source=SOURCE_DEFAULT)


def get_setting(
    key: str,
    tenant_id: str | None = None,
    *,
    default: Any = MISSING,
    db: Any = None,
) -> Any:
    """取一个白名单键的生效值。

    `default` 只在**键不在白名单**时兜底：不给 `default` 就 422，
    这样调用方写错键名时会立刻发现，而不是安静地拿到一个错的默认值。
    """
    if not is_allowed(key):
        if default is MISSING:
            require_allowed(key)
        return default
    return resolve(key, tenant_id, db=db).value


def get_settings(
    tenant_id: str | None = None,
    *,
    db: Any = None,
) -> dict[str, ResolvedSetting]:
    """解析全部白名单键的生效值（一次数据库查询读回整个租户的配置）。"""
    scope = tenant_id or current_tenant()
    if not enabled():
        # 开关关闭：逐字节等价于直接读 Settings。
        return {
            key: ResolvedSetting(
                key=key,
                value=settings_value(key),
                source=SOURCE_ENV if env_explicit(key) else SOURCE_DEFAULT,
            )
            for key in WHITELIST
        }

    result: dict[str, ResolvedSetting] = {}
    pending: list[str] = []
    # 1) 显式环境变量优先：运维的最终控制权。
    for key in WHITELIST:
        if env_explicit(key):
            result[key] = ResolvedSetting(key=key, value=settings_value(key), source=SOURCE_ENV)
        else:
            pending.append(key)

    # 2) 租户级覆盖（界面改的），命中即热生效。
    stored = _load_tenant_values(scope, pending, db)
    for key in pending:
        if key in stored:
            result[key] = ResolvedSetting(key=key, value=stored[key], source=SOURCE_TENANT)
        else:
            # 3) Settings 的默认值。
            result[key] = ResolvedSetting(key=key, value=settings_value(key), source=SOURCE_DEFAULT)
    return result

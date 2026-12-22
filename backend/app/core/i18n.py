"""服务端 i18n：把面向用户的文案按当前请求的语言翻译。

后端的错误文案是硬编码中文（`AppError(message=...)` 遍布 80 多个文件），
前端只翻译了界面文案，于是英文用户看到的是「界面是英文、报错是中文」。
这里补的是**服务端消息层**，不是「把后端所有中文都翻译掉」——
人设档案、工作流 DSL 那些是**内容数据**，不是文案，不进词表。

几个要点：

- **查表**：`backend/app/i18n/en.json` 是 `{"中文原文": "English"}`。
  查不到就**原样返回中文**，绝不抛错、绝不返回空串——翻译失败不能把请求搞挂。
- **模板**：键里带 `{占位符}` 的是 f-string 文案。运行时先按整串精确匹配，
  匹配不上再把模板编译成正则去匹配，命中的话把捕获到的值回填进英文模板。
  这样「Agent {id} 不存在」这种带变量的文案也能翻译。
- **语言来源**：服务端偏好（`Preference["language"]`）> `Accept-Language` 头 > 默认中文，
  优先级在 `current_locale()` 里实现，见 `app/core/request_context.py`。
- **开关**：`settings.server_i18n_enabled` 默认关。关着时 `translate()` 原样返回，
  错误响应体与从前逐字节一致。

详细说明见 `docs/features/operations/server-i18n.md`。
"""

from __future__ import annotations

import json
import logging
import re
from functools import partial
from importlib import import_module
from pathlib import Path
from typing import TYPE_CHECKING, Any

from app.core.config import settings
from app.core.request_context import locale_var, preference_locale_var
from app.core.tenancy import current_tenant

_load_entities = partial(import_module, "app.models.entities")


if TYPE_CHECKING:  # 只在类型检查时需要，运行时避免 core → models 的导入环
    from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

# 受支持的语言。两套命名并存：前端存 "zh-CN"（Preferences.tsx），
# 后端模板目录用 "zh"（agent_templates.py），这里统一到短码。
SUPPORTED_LOCALES: tuple[str, ...] = ("zh", "en")
DEFAULT_LOCALE = "zh"

# 服务端偏好表里的键名（前端写的是 REMOTE_LANGUAGE = "language"）。
LOCALE_PREFERENCE_KEY = "language"

# 词表目录：每个语言一个 JSON 文件（{"中文原文": "English"}）。
_TABLE_DIR = Path(__file__).resolve().parents[1] / "i18n"

# 词表缓存：{locale: {"中文原文": "English"}}。
_TABLES: dict[str, dict[str, str]] = {}
# 模板正则缓存：{locale: [(正则, 英文模板, [(捕获组名, 占位符名)], 字面量长度)]}。
_PATTERNS: dict[str, list[tuple[re.Pattern[str], str, list[tuple[str, str]], int]]] = {}

_PLACEHOLDER = re.compile(r"\{([^{}]*)\}")
# 模板键都是中文文案（词表里没有纯英文的模板），所以不含中文的文本不可能命中模板，
# 直接跳过模板扫描——省掉每次未命中时的正则遍历。
_HAS_CJK = re.compile(r"[\u4e00-\u9fff]")


# ---------------------------------------------------------------------------
# 语言归一
# ---------------------------------------------------------------------------


def normalize_locale(value: str | None) -> str | None:
    """把语言标记归一成受支持的语言；认不出来返回 None。

    `"zh-CN"` / `"zh_CN"` / `"zh"` 都归到 `"zh"`，`"en-US"` 归到 `"en"`。
    返回 None 而不是默认语言，是为了让调用方能区分「明确要中文」和「没给」。
    """
    if not isinstance(value, str):
        return None
    tag = value.strip().replace("_", "-").lower()
    if not tag:
        return None
    primary = tag.split("-", 1)[0]
    if primary in SUPPORTED_LOCALES:
        return primary
    return None


def parse_accept_language(header: str | None) -> str | None:
    """从 `Accept-Language` 头里挑一个受支持的语言。

    按 q 值从高到低取第一个受支持的（q=0 表示「不接受」，跳过）；
    都没有就返回 None，由调用方回落到默认中文。
    """
    if not header:
        return None
    candidates: list[tuple[float, int, str]] = []
    for index, part in enumerate(header.split(",")):
        piece = part.strip()
        if not piece:
            continue
        tag, _, params = piece.partition(";")
        quality = 1.0
        for param in params.split(";"):
            name, _, value = param.partition("=")
            if name.strip().lower() == "q":
                try:
                    quality = float(value.strip())
                except ValueError:
                    quality = 0.0
        if quality <= 0:
            continue
        candidates.append((-quality, index, tag.strip()))
    for _, _, tag in sorted(candidates):
        locale = normalize_locale(tag)
        if locale:
            return locale
    return None


def current_locale() -> str:
    """当前请求生效的语言：服务端偏好 > `Accept-Language` 头 > 默认中文。"""
    preferred = preference_locale_var.get()
    if preferred:
        return preferred
    header = locale_var.get()
    if header:
        return header
    return DEFAULT_LOCALE


# ---------------------------------------------------------------------------
# 词表
# ---------------------------------------------------------------------------


def load_table(locale: str) -> dict[str, str]:
    """读某个语言的词表。读不到就是空表（不抛错）。"""
    if locale in _TABLES:
        return _TABLES[locale]
    table: dict[str, str] = {}
    path = _TABLE_DIR / f"{locale}.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.warning("i18n 词表读取失败：%s", path, exc_info=True)
        raw = {}
    if isinstance(raw, dict):
        for key, value in raw.items():
            if isinstance(key, str) and isinstance(value, str) and value.strip():
                table[key] = value
    _TABLES[locale] = table
    return table


def _placeholder_names(template: str) -> list[str]:
    """取模板里的占位符名字（`{name!r}` → `name`，`{count:>3}` → `count`）。"""
    names = []
    for body in _PLACEHOLDER.findall(template):
        names.append(body.split("!", 1)[0].split(":", 1)[0].strip())
    return names


def _compile_patterns(locale: str) -> list[tuple[re.Pattern[str], str, list[tuple[str, str]], int]]:
    """把词表里的模板键编译成正则：字面量原样保留，`{占位符}` 变成捕获组。

    按字面量长度倒序排：更具体的模板先试，避免宽松的模板抢走匹配。
    """
    if locale in _PATTERNS:
        return _PATTERNS[locale]
    patterns: list[tuple[re.Pattern[str], str, list[tuple[str, str]], int]] = []
    for key, value in load_table(locale).items():
        if "{" not in key:
            continue
        names = _placeholder_names(key)
        if not names:
            continue
        parts: list[str] = []
        mapping: list[tuple[str, str]] = []
        last = 0
        for index, match in enumerate(_PLACEHOLDER.finditer(key)):
            parts.append(re.escape(key[last : match.start()]))
            group = f"g{index}"
            mapping.append((group, names[index]))
            parts.append(f"(?P<{group}>.+?)")
            last = match.end()
        parts.append(re.escape(key[last:]))
        try:
            regex = re.compile("".join(parts), re.DOTALL)
        except re.error:
            logger.warning("i18n 模板正则编译失败，跳过：%r", key)
            continue
        literal_length = len(key) - sum(len(body) for body in _PLACEHOLDER.findall(key))
        patterns.append((regex, value, mapping, literal_length))
    patterns.sort(key=lambda item: -item[3])
    _PATTERNS[locale] = patterns
    return patterns


def _match_template(text: str, locale: str) -> str | None:
    """用模板正则匹配一条文案，命中就回填占位符并返回英文；没命中返回 None。"""
    for regex, template, mapping, _ in _compile_patterns(locale):
        matched = regex.fullmatch(text)
        if matched is None:
            continue
        captured = {name: matched.group(group) for group, name in mapping}
        # 按占位符**名字**回填：英文模板里占位符换了顺序也不怕。
        parts: list[str] = []
        last = 0
        filled_ok = True
        for placeholder in _PLACEHOLDER.finditer(template):
            body = placeholder.group(1)
            name = body.split("!", 1)[0].split(":", 1)[0].strip()
            value = captured.get(name)
            if value is None:
                filled_ok = False
                break
            parts.append(template[last : placeholder.start()])
            parts.append(value)
            last = placeholder.end()
        if not filled_ok:
            # 有占位符没填上：译文不可信，宁可回落中文。
            return None
        parts.append(template[last:])
        return "".join(parts)
    return None


# ---------------------------------------------------------------------------
# 翻译入口
# ---------------------------------------------------------------------------


def translate(text: str, locale: str | None = None) -> str:
    """把中文文案翻译成目标语言。查不到就原样返回。

    - `locale` 省略时用当前请求的语言（见 `current_locale()`）；
    - 永远不抛错、永远不返回空串；
    - 目标语言是中文（或开关关着）时原样返回。
    """
    if not isinstance(text, str) or not text:
        return text
    if not settings.server_i18n_enabled:
        return text
    try:
        target = normalize_locale(locale) if locale is not None else current_locale()
        if target is None or target == DEFAULT_LOCALE:
            return text
        table = load_table(target)
        if not table:
            return text
        direct = table.get(text)
        if direct:
            return direct
        if not _HAS_CJK.search(text):
            # 不是中文文案，模板也匹配不上（模板的字面量都是中文）。
            return text
        matched = _match_template(text, target)
        if matched:
            return matched
    except Exception:  # 翻译失败不该把请求搞挂
        logger.warning("i18n 翻译失败，回落原文", exc_info=True)
    return text


# ---------------------------------------------------------------------------
# 服务端偏好里的语言
# ---------------------------------------------------------------------------


def preference_locale(db: Session, user_id: str) -> str | None:
    """读服务端偏好里的语言（键 `"language"`）。没有或认不出来返回 None。

    偏好按**人**存（`Preference` 主键是 tenant_id + user_id + key），
    所以同一个人换几把密钥登录，看到的是同一份语言偏好。
    """
    if not user_id:
        return None
    Preference = _load_entities().Preference

    try:
        row = db.get(Preference, (current_tenant(), user_id, LOCALE_PREFERENCE_KEY))
    except Exception:
        logger.warning("读取语言偏好失败", exc_info=True)
        return None
    if row is None:
        return None
    try:
        value: Any = json.loads(row.value_json)
    except ValueError:
        return None
    if not isinstance(value, str):
        return None
    return normalize_locale(value)


def apply_preference_locale(db: Session, user_id: str) -> str | None:
    """把服务端偏好里的语言写进 contextvar（优先级高于 `Accept-Language`）。

    必须在**解析出「人」之后**调用——偏好按人存，人还没解析出来就读不到。
    请求结束时由中间件统一 reset，不存在跨请求串味。
    """
    locale = preference_locale(db, user_id)
    if locale:
        preference_locale_var.set(locale)
    return locale

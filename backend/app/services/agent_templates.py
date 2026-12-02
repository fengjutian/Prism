"""Agent 模板目录：把一份角色定义变成可创建的 Agent。

模板是什么：一份 Markdown 文件，YAML 文件头（`name` / `description` / `color` /
`emoji` / `vibe`）+ 一份人格正文。**正文直接当作 Agent 的 system prompt**，
就得到一个「后端架构师」「营销策略师」这类专精角色。

目录布局（`backend/app/agent_templates/library/`）::

    library/
      en/divisions.json          分类元数据（显示名 / 图标名 / 颜色）
      en/<division>/*.md        角色定义
      zh/...

三条约定（跟上游 agency-agents 一致）：

- **slug 取文件名**，不取文件头里的 `name`。这样中英两份文件天然配对：
  同一个 slug 是同一个角色的两种语言。
- **没有对应语言就不回落**：请求 `zh` 时，只有中文有文件的角色会出现。
- `divisions.json` 是分类的**唯一事实来源**：增删分类要同时改它与磁盘目录。

## 与 Octop 的差别

Octop 的 `SubagentCatalog` 是给 `spawn_subagent` 用的**运行时目录**（派活时按 slug 找）。
我们把它做成**创建时的模板**——用户挑一个模板，平台在 `agents` 表里创建一行真正的 Agent，
之后它跟手建的 Agent 完全一样（可编辑、可绑定技能、可被 `spawn_subagent` 派活）。

差别带来的好处：模板不产生执行能力，Agent 才有；因此治理链、版本、审计全都复用现成的，
不用为「模板派生」再开一套旁路。
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.models.entities import Agent
from app.services.model_providers.local_catalog import effective_default_model
from app.services.secrets import assert_secrets_exist
from app.services.skills import assert_skills_exist

logger = logging.getLogger(__name__)

TEMPLATES_ROOT = Path(__file__).resolve().parents[1] / "agent_templates"
LIBRARY_ROOT = TEMPLATES_ROOT / "library"

SUPPORTED_LOCALES = ("zh", "en")
DEFAULT_LOCALE = "zh"

# Agent.system_prompt 的上限**不在这里写死**：由配置与上下文预算派生
# （见 settings.system_prompt_limit），DTO 校验、界面输入框读的是同一个值。
# 写死的常量会让运维改配置不生效，也和真正的校验对不上。
TRUNCATION_MARKER = "\n…（模板正文过长，已截断）\n"


def system_prompt_limit() -> int:
    """system prompt 的实际上限（与 DTO 校验、界面上限同源）。"""
    return settings.system_prompt_limit

_CLOSING_FENCE = re.compile(r"^---[ \t]*$", re.MULTILINE)
_MAX_HEADER_CHARS = 4096


@dataclass(frozen=True)
class Division:
    """一个分类（目录）。"""

    id: str
    label: str
    icon: str = ""
    color: str = ""


@dataclass(frozen=True)
class AgentTemplate:
    """一个角色模板。"""

    slug: str
    division: str
    locale: str
    name: str
    description: str
    content: str
    emoji: str = ""
    color: str = ""
    vibe: str = ""


@dataclass
class AgentCatalog:
    """模板目录。"""

    templates: dict[str, dict[str, AgentTemplate]] = field(default_factory=dict)
    divisions: dict[str, list[Division]] = field(default_factory=dict)

    def locales_of(self, slug: str) -> list[str]:
        return sorted(self.templates.get(slug, {}))

    def list_templates(
        self,
        *,
        locale: str = DEFAULT_LOCALE,
        division: str | None = None,
        query: str | None = None,
    ) -> list[AgentTemplate]:
        """按语言列出模板，可按分类与关键字过滤。"""
        normalized = normalize_locale(locale)
        items: list[AgentTemplate] = []
        for per_locale in self.templates.values():
            template = per_locale.get(normalized)
            if template is not None:
                items.append(template)
        if division:
            items = [item for item in items if item.division == division]
        needle = (query or "").strip().lower()
        if needle:
            items = [
                item
                for item in items
                if needle in item.name.lower()
                or needle in item.description.lower()
                or needle in item.slug.lower()
            ]
        items.sort(key=lambda item: (item.division, item.slug))
        return items

    def get(self, slug: str, *, locale: str = DEFAULT_LOCALE) -> AgentTemplate | None:
        per_locale = self.templates.get(slug)
        if not per_locale:
            return None
        return per_locale.get(normalize_locale(locale))

    def list_divisions(self, *, locale: str = DEFAULT_LOCALE) -> list[Division]:
        return self.divisions.get(normalize_locale(locale), [])


def normalize_locale(locale: str | None) -> str:
    """把 `zh-CN` / `en_US` 之类的写法收敛到受支持的语言。"""
    value = (locale or "").strip().lower().replace("_", "-")
    if not value:
        return DEFAULT_LOCALE
    head = value.split("-", 1)[0]
    if head in SUPPORTED_LOCALES:
        return head
    return DEFAULT_LOCALE


def parse_agent_markdown(text: str) -> tuple[dict, str]:
    """解析角色定义文件，返回 (文件头, 正文)。

    文件头缺失或不是映射时**显式报错**：一份没有 `name` 的角色定义没法进目录，
    静默跳过只会让人以为目录里没有这个角色。
    """
    content = text.removeprefix("\ufeff").replace("\r\n", "\n").lstrip()
    opening, _, remaining = content.partition("\n")
    closing = _CLOSING_FENCE.search(remaining)
    if opening.rstrip() != "---" or closing is None:
        raise ValueError("角色定义缺少 YAML 文件头")
    if closing.start() > _MAX_HEADER_CHARS:
        raise ValueError("角色定义文件头过长")
    try:
        metadata = yaml.safe_load(remaining[: closing.start()])
    except yaml.YAMLError as exc:
        raise ValueError(f"角色定义文件头不是合法 YAML: {exc}") from exc
    if not isinstance(metadata, dict):
        raise ValueError("角色定义文件头不是映射")
    body = remaining[closing.end():].strip()
    return metadata, body


def _read_divisions(locale_root: Path) -> list[Division]:
    path = locale_root / "divisions.json"
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning(
            "divisions.json 解析失败，已跳过",
            extra={"fields": {"path": str(path), "reason": str(exc)}},
        )
        return []
    raw = data.get("divisions") if isinstance(data, dict) else None
    if not isinstance(raw, dict):
        return []
    out: list[Division] = []
    for division_id, meta in sorted(raw.items()):
        if not isinstance(meta, dict):
            continue
        out.append(
            Division(
                id=str(division_id),
                label=str(meta.get("label") or division_id),
                icon=str(meta.get("icon") or ""),
                color=str(meta.get("color") or ""),
            )
        )
    return out


def load_catalog(root: Path = LIBRARY_ROOT) -> AgentCatalog:
    """扫描模板目录，构造目录对象。

    单个文件坏了就跳过，不影响其它模板——490 个文件里坏一个，
    不该让整个模板功能起不来。
    """
    catalog = AgentCatalog()
    if not root.is_dir():
        logger.warning("模板目录不存在", extra={"fields": {"root": str(root)}})
        return catalog

    for locale_dir in sorted(root.iterdir()):
        if not locale_dir.is_dir():
            continue
        locale = locale_dir.name
        if locale not in SUPPORTED_LOCALES:
            continue
        catalog.divisions[locale] = _read_divisions(locale_dir)

        for division_dir in sorted(locale_dir.iterdir()):
            if not division_dir.is_dir():
                continue
            division = division_dir.name
            for path in sorted(division_dir.glob("*.md")):
                slug = path.stem
                try:
                    metadata, body = parse_agent_markdown(path.read_text(encoding="utf-8"))
                except (OSError, UnicodeDecodeError, ValueError) as exc:
                    logger.warning(
                        "角色定义无效，已跳过",
                        extra={"fields": {"file": path.name, "reason": str(exc)}},
                    )
                    continue
                name = str(metadata.get("name") or "").strip()
                if not name:
                    logger.warning(
                        "角色定义缺少 name，已跳过", extra={"fields": {"file": path.name}}
                    )
                    continue
                template = AgentTemplate(
                    slug=slug,
                    division=division,
                    locale=locale,
                    name=name,
                    description=str(metadata.get("description") or "").strip(),
                    content=body,
                    emoji=str(metadata.get("emoji") or "").strip(),
                    color=str(metadata.get("color") or "").strip(),
                    vibe=str(metadata.get("vibe") or "").strip(),
                )
                catalog.templates.setdefault(slug, {})[locale] = template

    logger.info(
        "Agent 模板目录已加载",
        extra={
            "fields": {
                "templates": len(catalog.templates),
                "locales": sorted({loc for per in catalog.templates.values() for loc in per}),
            }
        },
    )
    return catalog


_catalog: AgentCatalog | None = None


def get_catalog() -> AgentCatalog:
    """进程内缓存的目录。"""
    global _catalog
    if _catalog is None:
        _catalog = load_catalog()
    return _catalog


def refresh_catalog() -> AgentCatalog:
    """重新扫描目录（模板文件改动后调用）。"""
    global _catalog
    _catalog = load_catalog()
    return _catalog


def truncate_prompt(content: str) -> tuple[str, bool]:
    """把模板正文截到 system prompt 上限，返回 (正文, 是否被截断)。"""
    limit = system_prompt_limit()
    if len(content) <= limit:
        return content, False
    keep = limit - len(TRUNCATION_MARKER)
    return content[:keep] + TRUNCATION_MARKER, True


def instantiate_agent(
    db,  # noqa: ANN001 - Session，避免在类型标注里拉进 sqlalchemy
    template: AgentTemplate,
    *,
    name: str | None = None,
    description: str | None = None,
    model: str | None = None,
    skill_names: list[str] | None = None,
    secret_names: list[str] | None = None,
) -> tuple[Agent, bool]:
    """按模板创建一个 Agent，返回 (Agent, 正文是否被截断)。

    创建出来的就是普通的 Agent：可编辑、可绑技能、可被 `spawn_subagent` 派活。
    模板本身不产生执行能力。
    """
    skills = list(skill_names or [])
    secrets = list(secret_names or [])
    assert_skills_exist(db, skills)
    assert_secrets_exist(db, secrets)

    prompt, truncated = truncate_prompt(template.content)
    agent_name = (name or template.name).strip() or template.name
    agent = Agent(
        name=agent_name[:120],
        description=(description if description is not None else template.description)[:2000],
        system_prompt=prompt,
        model=model or effective_default_model(),
        skill_names=skills,
        secret_names=secrets,
    )
    db.add(agent)
    db.flush()
    return agent, truncated


def require_template(slug: str, *, locale: str = DEFAULT_LOCALE) -> AgentTemplate:
    """取模板；不存在或该语言没有就报 404。"""
    template = get_catalog().get(slug, locale=locale)
    if template is None:
        raise AppError(
            ErrorCode.NOT_FOUND,
            f"没有名为 {slug} 的 Agent 模板（语言 {normalize_locale(locale)}）",
            status_code=404,
            details={"slug": slug, "locale": normalize_locale(locale)},
        )
    return template

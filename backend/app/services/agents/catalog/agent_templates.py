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
from sqlalchemy import select

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.tenancy import current_tenant
from app.core.tool_bindings import check_binding_count
from app.models.entities import Agent, Skill
from app.services.agents.catalog.expert_meta import BundledSubagent, ExpertMeta, load_expert_catalog
from app.services.agents.catalog.template_state import snapshot
from app.services.agents.catalog.tool_packages import PACKAGES
from app.services.governance.secrets import assert_secrets_exist
from app.services.model_providers.local_catalog import effective_default_model
from app.services.skills_catalog.skills import assert_skills_exist

logger = logging.getLogger(__name__)

TEMPLATES_ROOT = Path(__file__).resolve().parents[3] / "agent_templates"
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
    # 专家元数据（欢迎语 / 快捷提示 / 捆绑技能 / 捆绑子代理）。
    # 没有配专家元数据的模板这里是 None——大多数角色模板不需要这一层。
    expert: ExpertMeta | None = None


@dataclass
class AgentCatalog:
    """模板目录。"""

    templates: dict[str, dict[str, AgentTemplate]] = field(default_factory=dict)
    divisions: dict[str, list[Division]] = field(default_factory=dict)
    experts: dict[str, ExpertMeta] = field(default_factory=dict)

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
                if needle in item.name.lower() or needle in item.description.lower() or needle in item.slug.lower()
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
    body = remaining[closing.end() :].strip()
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

    # 专家元数据是**语言无关**的一份：同一个 slug 的中英模板共用同一份
    # quick_prompts / 捆绑资源。放在根目录而不是 locale 目录下，
    # 免得每加一种语言就要复制一份（而且迟早会忘记同步）。
    catalog.experts = load_expert_catalog(root).experts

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
                    logger.warning("角色定义缺少 name，已跳过", extra={"fields": {"file": path.name}})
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
                    expert=catalog.experts.get(slug),
                )
                catalog.templates.setdefault(slug, {})[locale] = template

    logger.info(
        "Agent 模板目录已加载",
        extra={
            "fields": {
                "templates": len(catalog.templates),
                "experts": len(catalog.experts),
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


def truncate_prompt(content: str) -> tuple[str, bool]:
    """把模板正文截到 system prompt 上限，返回 (正文, 是否被截断)。"""
    limit = system_prompt_limit()
    if len(content) <= limit:
        return content, False
    keep = limit - len(TRUNCATION_MARKER)
    return content[:keep] + TRUNCATION_MARKER, True


def _merge_bundled_skills(db, names: list[str], bundled: tuple[str, ...]) -> tuple[list[str], list[str]]:
    """把捆绑技能并进技能列表。

    返回 (最终技能列表, 跳过未绑定技能列表)。

    **捆绑技能不存在时跳过而不是报错**：内置技能默认停用、依赖配置门控，
    模板写死一个当前环境没有的技能就让整个创建失败，是把内容库的假设
    强加给运行环境。用户仍然可以在创建后手动绑上。
    """
    merged = list(names)
    skipped: list[str] = []
    for skill in bundled:
        if skill in merged:
            continue
        if db.scalar(select(Skill).where(Skill.name == skill)) is None:
            skipped.append(skill)
            continue
        merged.append(skill)
    return merged, skipped


def _unique_agent_name(db, base: str, taken: set[str] | None = None) -> str:
    """给 Agent 分配一个租户内唯一的名字。

    名字在租户内唯一（`agents` 表的唯一约束），所以**创建时要主动避让**——
    同一个模板建两次就会撞名，撞了就是一条 500 错误。

    `taken` 是本次创建过程中已经占用的名字：同一事务里刚 `add` 的行还没 flush，
    SQL 查不到，只查数据库是不够的。
    """
    base = base[:120] or "Agent"
    used = set(taken or ())
    used.update(str(row) for row in db.scalars(select(Agent.name)).all() if row)
    candidate = base
    suffix = 1
    while candidate in used:
        suffix += 1
        candidate = f"{base}-{suffix}"[:120]
    return candidate


def _create_bundled_subagents(db, parent: Agent, bundled: tuple[BundledSubagent, ...]) -> list[Agent]:
    """为捆绑子代理各创建一行 Agent。

    子代理就是**普通的 Agent 行**——它有自己的提示词、能被 `spawn_subagent` 派活。
    这是与 Octop 的差别：Octop 的子代理是工作区里的 md 文件，运行时现找；
    我们落库，因此版本、审计、租户隔离全都自动生效。

    名字加后缀避免与既有 Agent 撞名（名字在租户内唯一）。
    """
    created: list[Agent] = []
    taken: set[str] = set()
    for spec in bundled:
        candidate = _unique_agent_name(db, f"{parent.name}-{spec.name}", taken)
        taken.add(candidate)
        child = Agent(
            name=candidate,
            description=spec.description[:2000],
            system_prompt=spec.system_prompt,
            model=parent.model,
            skill_names=list(parent.skill_names),
            default_knowledge_base_ids=list(parent.default_knowledge_base_ids),
            secret_names=list(parent.secret_names),
            tool_scope=parent.tool_scope,
            tool_names=list(parent.tool_names),
            sensitivity_cap=parent.sensitivity_cap,
            directory_guard_enabled=parent.directory_guard_enabled,
        )
        db.add(child)
        created.append(child)
    if created:
        db.flush()
    return created


def instantiate_agent(
    db,
    template: AgentTemplate,
    *,
    name: str | None = None,
    description: str | None = None,
    model: str | None = None,
    skill_names: list[str] | None = None,
    secret_names: list[str] | None = None,
    with_subagents: bool = True,
) -> tuple[Agent, bool]:
    """按模板创建一个 Agent，返回 (Agent, 正文是否被截断)。

    创建出来的就是普通的 Agent：可编辑、可绑技能、可被 `spawn_subagent` 派活。
    模板本身不产生执行能力。

    如果模板配了专家元数据，还会：
    - 把捆绑技能并进 `skill_names`（技能不存在时跳过，不让创建失败）；
    - 把捆绑子代理各创建成一行 Agent（`with_subagents=False` 时不建）；
    - 把欢迎语与快捷提示落到 Agent 行上（呈现层元数据，不进版本快照）。

    `with_subagents=False` 给批量安装默认专家用，避免一次安装制造大量额外 Agent。
    """
    expert = template.expert
    if expert:
        if any(key not in PACKAGES for key in expert.tool_packages):
            raise AppError(ErrorCode.VALIDATION_ERROR, "模板引用的工具包不存在，请检查模板配置。", status_code=422)
        check_binding_count(expert.tools)
    skills, skipped_skills = _merge_bundled_skills(db, list(skill_names or []), expert.skills if expert else ())
    secrets = list(secret_names or [])
    assert_skills_exist(db, skills)
    assert_secrets_exist(db, secrets)

    prompt, truncated = truncate_prompt(template.content)
    agent_name = (name or template.name).strip() or template.name
    # **显式指定的名字不改**：用户叫「我的历史学家」就是「我的历史学家」，
    # 悄悄变成「我的历史学家-2」会让用户以为自己建错了。
    # 只有模板默认名撞车时才自动避让。
    final_name = agent_name[:120] if name else _unique_agent_name(db, agent_name)
    agent = Agent(
        name=final_name,
        template_state=snapshot(template),
        tool_scope="allowlist" if expert and expert.tools else "all_allowed",
        description=(description if description is not None else template.description)[:2000],
        system_prompt=prompt,
        model=model or effective_default_model(),
        skill_names=skills,
        secret_names=secrets,
        tool_names=list(expert.tools if expert else ()),
        welcome_message=expert.welcome_message if expert else None,
        quick_prompts=[
            {
                "title": item.title,
                "prompt": item.prompt,
                "icon": item.icon,
                "color": item.color,
            }
            for item in (expert.quick_prompts if expert else ())
        ],
    )
    db.add(agent)
    db.flush()

    if with_subagents and expert and expert.subagents:
        _create_bundled_subagents(db, agent, expert.subagents)

    if skipped_skills:
        logger.info(
            "捆绑技能不存在，已跳过绑定",
            extra={
                "fields": {
                    "template": template.slug,
                    "skipped": sorted(skipped_skills),
                    "tenant": current_tenant(),
                }
            },
        )
    return agent, truncated


def default_templates(*, locale: str = DEFAULT_LOCALE) -> list[AgentTemplate]:
    """默认专家：`experts.json` 里标了 `default_expert` 的模板（按 slug 排序）。

    只有**当前语言真的有模板**的才算——默认专家不该为了凑数回落到另一种语言。
    """
    catalog = get_catalog()
    items: list[AgentTemplate] = []
    for slug, meta in catalog.experts.items():
        if not meta.default_expert:
            continue
        template = catalog.get(slug, locale=locale)
        if template is not None:
            items.append(template)
    items.sort(key=lambda item: item.slug)
    return items


def install_defaults(db, *, locale: str = DEFAULT_LOCALE) -> tuple[list[Agent], list[str], bool]:
    """把默认专家装进当前租户，返回 (新建的 Agent, 跳过的名字, 是否有正文被截断)。

    **按名字跳过而不是报错**：这个按钮就是「补齐还没装的默认专家」，
    重复点一次不该造出一堆 `-2`。已存在的同名 Agent 一律不动——用户可能改过它。

    不连带建捆绑子代理：一次装十来个专家已经够多了，再给每个专家塞几个子 Agent
    会把工作区淹掉。
    """
    templates = default_templates(locale=locale)
    existing = {str(name) for name in db.scalars(select(Agent.name)).all() if name}
    created: list[Agent] = []
    skipped: list[str] = []
    truncated_any = False
    for template in templates:
        if template.slug == "document-writer" and template.name not in existing and "企业文档专家" in existing:
            skipped.append("企业文档专家")
            continue
        if template.name == "PPT 专家" and "演示文稿专家" in existing:
            skipped.append("演示文稿专家")
            continue
        if template.name in existing:
            skipped.append(template.name)
            continue
        agent, truncated = instantiate_agent(db, template, with_subagents=False)
        truncated_any = truncated_any or truncated
        existing.add(agent.name)
        created.append(agent)
    return created, skipped, truncated_any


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

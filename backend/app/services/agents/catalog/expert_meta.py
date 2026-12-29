"""专家元数据：模板的「呈现层配置」与「捆绑资源」。

这是从 Octop 的 `infra/agents/experts/` 搬来的**机制**（不是内容）。
Octop 的 Expert 是一个带 manifest 的工作区目录；我们把它落到现有的模板库上，
用一个平铺的 JSON 描述每个专家额外带什么。

## 为什么不做成目录

Octop 的专家目录里除了 manifest 还有 `SOUL.md` / `IDENTITY.md` / `skills/` / `agents/`。
我们已有的 271 个角色模板是**单文件**形态（一个 md + YAML 头），正文直接当
system prompt 用。为了加一层元数据就把 271 个文件全改成目录树，代价远大于收益——
所以元数据单独放一个 JSON，模板正文一个字不动。

## 一个 JSON 长什么样

```json
{
  "experts": {
    "ops-engineer": {
      "welcome_message": "告诉我你要排查的运维问题",
      "quick_prompts": [
        {"title": "K8s Pod 排障", "prompt": "请给出排查 Pod 异常的 kubectl 命令",
         "icon": "server", "color": "#e8f4ff"}
      ],
      "task_examples": ["每天 09:00 巡检集群"],
      "skills": ["git"],
      "subagents": [
        {"name": "日志分析员", "description": "专职读日志找根因",
         "system_prompt": "你是一名日志分析员……"}
      ]
    }
  }
}
```

字段语义：

- `welcome_message`：聊天页空态显示的一句话。
- `quick_prompts`：快捷提示，聊天页渲染成可点的起始问题。
- `task_examples`：自然语言任务范例（cron 场景的提示文案），仅展示不执行。
- `skills`：捆绑技能名。创建 Agent 时**自动绑定**（技能必须已存在，否则跳过并记录）。
- `subagents`：捆绑子代理。创建 Agent 时**连带创建子 Agent 行**。
- `default_expert`：默认专家。标了的模板会被「添加默认专家」一键装进工作区
  （见 `agent_templates.install_defaults`）；没标的不受影响。

## 为什么不进版本快照

欢迎语与快捷提示都是**界面呈现**用的东西，回滚配置不该把它们一起带回旧状态——
和 `secret_names` / 工具授权不进快照是同一个道理。见 `models/entities.py` 的注释。
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path

from app.services.agents.catalog.tool_packages import PACKAGES

logger = logging.getLogger(__name__)

EXPERTS_FILE_NAME = "experts.json"

# 快捷提示的长度上限。超长的提示词塞进聊天页会把版面撑坏，
# 而且它只是「省得用户打字」，不值得为它放宽校验。
MAX_QUICK_PROMPTS = 8
MAX_QUICK_PROMPT_TITLE = 80
MAX_QUICK_PROMPT_TEXT = 500
MAX_WELCOME_MESSAGE = 500
MAX_TASK_EXAMPLES = 10
MAX_TASK_EXAMPLE_TEXT = 300
MAX_BUNDLED_SKILLS = 10
MAX_BUNDLED_SUBAGENTS = 5
MAX_SUBAGENT_NAME = 120
MAX_SUBAGENT_DESCRIPTION = 500


@dataclass(frozen=True)
class QuickPrompt:
    """一条快捷提示。"""

    title: str
    prompt: str
    icon: str = ""
    color: str = ""


@dataclass(frozen=True)
class BundledSubagent:
    """一个捆绑子代理的定义。"""

    name: str
    system_prompt: str
    description: str = ""


@dataclass(frozen=True)
class ExpertMeta:
    """一个专家的额外元数据。"""

    slug: str
    welcome_message: str = ""
    quick_prompts: tuple[QuickPrompt, ...] = ()
    task_examples: tuple[str, ...] = ()
    skills: tuple[str, ...] = ()
    tools: tuple[str, ...] = ()
    tool_packages: tuple[str, ...] = ()
    subagents: tuple[BundledSubagent, ...] = ()
    # 默认专家：会被「添加默认专家」一键装进工作区（见 agent_templates.install_defaults）。
    # 不是所有带元数据的模板都是默认专家——大多数只是「挑出来创建」的模板。
    default_expert: bool = False


@dataclass
class ExpertCatalog:
    """专家元数据目录：slug -> 元数据。"""

    experts: dict[str, ExpertMeta] = field(default_factory=dict)

    def get(self, slug: str) -> ExpertMeta | None:
        return self.experts.get(slug)


def _as_text(value: object, limit: int) -> str:
    """取字符串并截断。非字符串一律当空串——脏数据不该让整个目录加载失败。"""
    if not isinstance(value, str):
        return ""
    text = value.strip()
    return text[:limit]


def _parse_quick_prompts(raw: object) -> tuple[QuickPrompt, ...]:
    """解析快捷提示列表。"""
    if not isinstance(raw, list):
        return ()
    prompts: list[QuickPrompt] = []
    for item in raw[:MAX_QUICK_PROMPTS]:
        if not isinstance(item, dict):
            continue
        title = _as_text(item.get("title"), MAX_QUICK_PROMPT_TITLE)
        prompt = _as_text(item.get("prompt"), MAX_QUICK_PROMPT_TEXT)
        # 标题与正文缺一不可：只有标题是按钮没内容，只有正文是没法展示的提示。
        if not title or not prompt:
            continue
        prompts.append(
            QuickPrompt(
                title=title,
                prompt=prompt,
                icon=_as_text(item.get("icon"), 40),
                color=_as_text(item.get("color"), 32),
            )
        )
    return tuple(prompts)


def _parse_task_examples(raw: object) -> tuple[str, ...]:
    """解析任务范例列表。"""
    if not isinstance(raw, list):
        return ()
    examples: list[str] = []
    for item in raw[:MAX_TASK_EXAMPLES]:
        text = _as_text(item, MAX_TASK_EXAMPLE_TEXT)
        if text:
            examples.append(text)
    return tuple(examples)


def _parse_skills(raw: object) -> tuple[str, ...]:
    """解析捆绑技能名列表。"""
    if not isinstance(raw, list):
        return ()
    names: list[str] = []
    for item in raw[:MAX_BUNDLED_SKILLS]:
        name = _as_text(item, 64)
        if name and name not in names:
            names.append(name)
    return tuple(names)


def _parse_tools(raw: object) -> tuple[str, ...]:
    """解析专家声明的工具能力契约；工具可暂未注册，运行时诊断会明确报告。"""
    if not isinstance(raw, list):
        return ()
    names: list[str] = []
    for item in raw:
        if isinstance(item, str) and item.strip():
            names.append(item.strip())
    return tuple(dict.fromkeys(names))


def _parse_subagents(raw: object) -> tuple[BundledSubagent, ...]:
    """解析捆绑子代理列表。"""
    if not isinstance(raw, list):
        return ()
    subagents: list[BundledSubagent] = []
    for item in raw[:MAX_BUNDLED_SUBAGENTS]:
        if not isinstance(item, dict):
            continue
        name = _as_text(item.get("name"), MAX_SUBAGENT_NAME)
        system_prompt = _as_text(item.get("system_prompt"), 20000)
        # 没有名字或没有提示词的子代理建出来也是废的：它没法被识别，也没法干活。
        if not name or not system_prompt:
            continue
        subagents.append(
            BundledSubagent(
                name=name,
                system_prompt=system_prompt,
                description=_as_text(item.get("description"), MAX_SUBAGENT_DESCRIPTION),
            )
        )
    return tuple(subagents)


def parse_expert_meta(slug: str, raw: object) -> ExpertMeta | None:
    """解析一个专家的元数据。数据不合法返回 None（跳过这个专家）。"""
    if not isinstance(raw, dict):
        return None
    packages = _parse_tools(raw.get("tool_packages"))
    tools = list(_parse_tools(raw.get("tools")))
    for package in packages:
        tools.extend(PACKAGES.get(package, ()))
    meta = ExpertMeta(
        slug=slug,
        welcome_message=_as_text(raw.get("welcome_message"), MAX_WELCOME_MESSAGE),
        quick_prompts=_parse_quick_prompts(raw.get("quick_prompts")),
        task_examples=_parse_task_examples(raw.get("task_examples")),
        skills=_parse_skills(raw.get("skills")),
        tools=tuple(dict.fromkeys(tools)),
        tool_packages=packages,
        subagents=_parse_subagents(raw.get("subagents")),
        default_expert=raw.get("default_expert") is True,
    )
    # 全空的专家没有意义，直接跳过——省得在目录里留一堆空壳。
    if not (
        meta.welcome_message
        or meta.quick_prompts
        or meta.task_examples
        or meta.skills
        or meta.tools
        or meta.tool_packages
        or meta.subagents
    ):
        return None
    return meta


def load_expert_catalog(root: Path) -> ExpertCatalog:
    """从 `experts.json` 加载专家元数据。

    文件不存在是**正常情况**（不是每个模板都配了专家元数据），不是错误。
    """
    catalog = ExpertCatalog()
    path = root / EXPERTS_FILE_NAME
    if not path.is_file():
        return catalog
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        logger.warning(
            "专家元数据文件解析失败，已忽略",
            extra={"fields": {"path": str(path), "reason": str(exc)}},
        )
        return catalog
    raw_experts = data.get("experts") if isinstance(data, dict) else None
    if not isinstance(raw_experts, dict):
        return catalog
    for slug, raw in raw_experts.items():
        meta = parse_expert_meta(str(slug), raw)
        if meta is not None:
            catalog.experts[meta.slug] = meta
    logger.info(
        "专家元数据已加载",
        extra={"fields": {"experts": len(catalog.experts), "path": str(path)}},
    )
    return catalog

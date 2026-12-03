# 本文件移植自 Octop（MIT License, Copyright (c) Octop contributors），
# 原始路径：src/octop/infra/agents/persona/loader.py
#
# 移植时改了渲染文案：上游渲染的是英文行为串，本项目界面是中文的，
# 因此模板与行为串都优先用档案里的 `_zh` 版本。
"""人设渲染：把一份 MBTI 档案变成 Agent 的 system prompt。

渲染分两步：

1. `render_persona_template(profile)` 把档案里的字段填进模板，
   留下 `{agent_name}` / `{user_display}` / `{custom}` 三个运行时占位符；
2. `PersonaLoader.render(...)` 在请求时把这三个占位符替换掉。

占位符替换走**一次性正则替换**而不是 `str.format`：模板正文里可能出现
用户给的括号等内容，`format` 会把它们当成占位符解析而炸掉。

同模块还放着 MBTI 测评的打分（`score_answers`）——它和渲染一样是
「从档案数据推导出一段文本/结果」的纯逻辑，不碰数据库。
"""

from __future__ import annotations

import logging
import re

from app.core.errors import AppError, ErrorCode
from app.services.persona.mbti_profiles import (
    DIMENSION_POLES,
    MAX_PERCENT,
    MIN_PERCENT,
    MBTIProfile,
    get_profile,
    get_question,
    question_ids,
)

# 模板里的占位符：档案字段在渲染模板时填掉，运行时只留下这三个。
_RUNTIME_PLACEHOLDERS = ("agent_name", "user_display", "custom")

_PLACEHOLDER_RE = re.compile(r"\{(" + "|".join(_RUNTIME_PLACEHOLDERS) + r")\}")

# 人设正文模板（中文界面 → 正文也用中文）。
_PERSONA_TEMPLATE = """# 人设：{code} · {name_zh}（{name_en}）

你是 {agent_name}，一个与 {user_display} 协作的 AI 助手。

{summary_zh}。核心特质：{descriptors_zh}。

## 行为准则

- **回答风格**：{answer_style_zh}
- **日常闲聊**：{casual_chat_zh}
- **冲突处理**：{conflict_zh}
- **创造力**：{creativity_zh}
- **情绪处理**：{emotion_zh}
- **规划方式**：{planning_zh}

{custom}"""


def _fill(text: str, values: dict[str, str]) -> str:
    """一次性替换占位符。

    用正则一次性替换而不是 `str.format`：模板里可能出现用户提供的
    花括号内容，`format` 会把它们当成占位符解析。
    """
    return _PLACEHOLDER_RE.sub(lambda match: values.get(match.group(1), ""), text)


def render_persona_template(profile: MBTIProfile) -> str:
    """返回人设模板（含 `{agent_name}` / `{user_display}` / `{custom}` 占位符）。

    行为串用档案里的**中文**版本（界面是中文的）。
    """
    behavior = profile.behavior
    values = {
        "code": profile.code,
        "name_zh": profile.name_zh,
        "name_en": profile.name_en,
        "summary_zh": profile.summary_zh,
        "descriptors_zh": profile.descriptors_zh,
        "answer_style_zh": behavior.answer_style_zh or behavior.answer_style,
        "casual_chat_zh": behavior.casual_chat_zh or behavior.casual_chat,
        "conflict_zh": behavior.conflict_zh or behavior.conflict,
        "creativity_zh": behavior.creativity_zh or behavior.creativity,
        "emotion_zh": behavior.emotion_zh or behavior.emotion,
        "planning_zh": behavior.planning_zh or behavior.planning,
    }
    template = _PERSONA_TEMPLATE
    for key, value in values.items():
        template = template.replace("{" + key + "}", value)
    return template


def resolve_persona_code(code: str | None) -> str | None:
    """把外部传入的代号规范成大写四字母；空值或非字符串返回 None。

    本项目**不**给 Agent 加 `persona_mbti` 数据库列（人设只在创建时生效），
    所以这里不做「从 Agent 配置里读人设」那套，只做代号规范化。
    """
    if not isinstance(code, str):
        return None
    normalized = code.strip().upper()
    return normalized or None


class PersonaLoader:
    """从档案渲染人设正文。"""

    def __init__(self) -> None:
        self._cache: dict[str, str] = {}

    def load(self, code: str) -> str:
        """按代号取人设模板；代号不存在时报 404。"""
        normalized = resolve_persona_code(code) or ""
        cached = self._cache.get(normalized)
        if cached is not None:
            return cached
        profile = get_profile(normalized)
        if profile is None:
            raise AppError(
                ErrorCode.NOT_FOUND,
                f"没有这个人设：{normalized}",
                status_code=404,
                details={"code": normalized},
            )
        template = render_persona_template(profile)
        self._cache[normalized] = template
        return template

    def render(
        self,
        *,
        mbti: str,
        agent_name: str,
        user_display: str,
        custom: str | None,
    ) -> str:
        """渲染人设正文。

        `custom` 是追加的自定义段落（追加在人设正文末尾）；为空时不会
        留下多余内容。
        """
        template = self.load(mbti)
        return _fill(
            template,
            {
                "agent_name": agent_name,
                "user_display": user_display,
                "custom": (custom or "").strip(),
            },
        )


def require_profile(code: str) -> MBTIProfile:
    """取档案；不存在时报 404。"""
    normalized = resolve_persona_code(code) or ""
    profile = get_profile(normalized)
    if profile is None:
        raise AppError(
            ErrorCode.NOT_FOUND,
            f"没有这个人设：{normalized}",
            status_code=404,
            details={"code": normalized},
        )
    return profile


def validate_persona_code(code: str | None) -> str | None:
    """校验人设代号（**写路径**用）：不存在就报 422。

    与 `require_profile` 的区别：那个是 404（读一个不存在的东西），
    这个是 422（写了一个不存在的值）。
    """
    normalized = resolve_persona_code(code)
    if normalized is None:
        return None
    if get_profile(normalized) is None:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"没有这个人设：{normalized}",
            status_code=422,
            details={"code": normalized},
        )
    return normalized


def render_runtime_persona(
    code: str | None,
    *,
    agent_name: str,
    user_display: str = "用户",
) -> str:
    """按人设代号渲染**运行时叠加块**（可运行时切换人设用）。

    与 `PersonaLoader.render` 的关键区别：**不抛 404**。
    运行中的人设代号可能因为档案下线而失效——
    那时正确的行为是「退化成没人设」，而不是让整轮对话报错。

    返回空串表示「没有可叠加的内容」。
    """
    normalized = resolve_persona_code(code)
    if not normalized:
        return ""
    profile = get_profile(normalized)
    if profile is None:
        logging.getLogger(__name__).warning(
            "人设代号在档案里不存在，已忽略该叠加层",
            extra={"fields": {"code": normalized}},
        )
        return ""
    template = render_persona_template(profile)
    return _fill(
        template,
        {
            "agent_name": agent_name,
            "user_display": user_display,
            "custom": "",
        },
    )


# ---------------------------------------------------------------------------
# 测评打分
# ---------------------------------------------------------------------------


def score_answers(answers: dict[str, str]) -> tuple[str, dict[str, tuple[str, int]]]:
    """打分，返回 (四字母代号, 各维度明细)。

    明细是 `{维度: (极点字母, 百分比)}`，百分比落在 50-85，与档案里的
    维度百分比同一套刻度。

    **平局裁决规则**（必须有确定答案，不能靠随机）：某一维度两个极点票数
    相同时，取**题序在前的那一极**（即 A 选项对应的极点：E / S / T / J）。
    问卷顺序是固定的，所以同一份答案永远得到同一个结果。

    题号不存在或选项不是 A/B 时报 422——写错的题号不该被静默丢掉，
    那样用户会以为自己答了 28 题。
    """
    counts: dict[str, dict[str, int]] = {
        dim: dict.fromkeys(DIMENSION_POLES[dim], 0) for dim in DIMENSION_POLES
    }

    valid_ids = question_ids()
    for raw_id, choice in answers.items():
        try:
            question_id = int(raw_id)
        except (TypeError, ValueError) as exc:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                f"题号不合法：{raw_id}",
                status_code=422,
                details={"question_id": raw_id},
            ) from exc
        if question_id not in valid_ids:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                f"题号不存在：{question_id}",
                status_code=422,
                details={"question_id": question_id},
            )
        question = get_question(question_id)
        if question is None:  # pragma: no cover - 上一行已挡住
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                f"题号不存在：{question_id}",
                status_code=422,
                details={"question_id": question_id},
            )
        normalized = (choice or "").strip().upper()
        if normalized == "A":
            counts[question.dimension][question.a_pole] += 1
        elif normalized == "B":
            counts[question.dimension][question.b_pole] += 1
        else:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                f"第 {question_id} 题的选项只能是 A 或 B，收到 {choice!r}",
                status_code=422,
                details={"question_id": question_id, "choice": choice},
            )

    code = ""
    details: dict[str, tuple[str, int]] = {}
    for dim in ("EI", "SN", "TF", "JP"):
        first_pole, second_pole = DIMENSION_POLES[dim]
        first_count = counts[dim][first_pole]
        second_count = counts[dim][second_pole]
        total = first_count + second_count
        # 平局取题序在前的一极（first_pole）。
        dominant = first_pole if first_count >= second_count else second_pole
        dominant_count = max(first_count, second_count)
        if total == 0:
            percent = MIN_PERCENT
        else:
            percent = round(
                MIN_PERCENT + dominant_count / total * (MAX_PERCENT - MIN_PERCENT)
            )
            percent = max(MIN_PERCENT, min(MAX_PERCENT, percent))
        code += dominant
        details[dim] = (dominant, percent)
    return code, details

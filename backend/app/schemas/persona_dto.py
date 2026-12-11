"""MBTI 人设相关的 DTO。

**这个文件是独立的**：集成方会把它合并进 `app/schemas/dto.py`，所以这里
不 import 本项目其它 DTO（避免合并时出现循环依赖）。唯一一处项目内依赖是
`app.core.config.settings`——`dto.py` 本来就 import 了它，合并时不会出现
重复定义。

数据结构与端点一一对应：

- `PersonaRead` / `PersonaListRead`：16 型档案与列表；
- `PersonaPreviewRead`：渲染后的人设正文；
- `PersonaInstantiate` / `PersonaInstantiateRead`：按人设创建 Agent；
- `PersonaQuestionRead` / `PersonaQuestionListRead`：28 题问卷；
- `PersonaScoreRequest` / `PersonaScoreRead`：测评打分。
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, computed_field, field_validator

from app.core.config import settings


def _assume_utc(value: object) -> object:
    """SQLite 不保存时区，读回来是 naive datetime，这里显式补上 UTC。

    与 `dto.py` 里的同名函数一致；这个文件保持独立，不 import 它。
    """
    if isinstance(value, datetime) and value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


UtcDatetime = Annotated[datetime, BeforeValidator(_assume_utc)]


# ---------------------------------------------------------------------------
# 档案
# ---------------------------------------------------------------------------


class PersonaDimensionsRead(BaseModel):
    """四个维度的取值。JSON 里是 `{"ei": ["I", 78], ...}`。"""

    ei: list[str | int]
    sn: list[str | int]
    tf: list[str | int]
    jp: list[str | int]


class PersonaBehaviorRead(BaseModel):
    """行为映射：6 个英文串 + 6 个中文串。"""

    answer_style: str
    casual_chat: str
    conflict: str
    creativity: str
    emotion: str
    planning: str
    answer_style_zh: str = ""
    casual_chat_zh: str = ""
    conflict_zh: str = ""
    creativity_zh: str = ""
    emotion_zh: str = ""
    planning_zh: str = ""


class PersonaRead(BaseModel):
    """一个人设档案的完整信息。"""

    code: str
    name_zh: str
    name_en: str
    nickname_zh: str
    summary_zh: str
    summary_en: str
    descriptors_zh: str
    descriptors_en: str
    dimensions: PersonaDimensionsRead
    behavior: PersonaBehaviorRead
    color: str
    symbol: str


class PersonaListRead(BaseModel):
    """16 型档案列表。"""

    personas: list[PersonaRead]
    total: int


class PersonaPreviewRead(BaseModel):
    """渲染后的人设正文（预览用，不落库）。"""

    code: str
    preview: str


# ---------------------------------------------------------------------------
# 按人设创建 Agent
# ---------------------------------------------------------------------------


class PersonaInstantiate(BaseModel):
    """按人设创建 Agent。可覆盖名称、描述与模型；技能与密钥按需勾选。"""

    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    model: str | None = Field(default=None, max_length=120)
    skill_names: list[str] = Field(default_factory=list, max_length=20)
    secret_names: list[str] = Field(default_factory=list, max_length=20)


class PersonaAgentRead(BaseModel):
    """创建出来的 Agent。

    字段与 `dto.py` 的 `AgentRead` 对齐（这里刻意不 import 它，免得合并
    进 `dto.py` 时出现循环依赖），前端可以直接复用同一套 Agent 渲染。
    """

    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    description: str | None
    system_prompt: str
    model: str
    skill_names: list[str]
    secret_names: list[str]
    created_at: UtcDatetime
    updated_at: UtcDatetime

    # pydantic 的 computed_field 必须叠在 property 之上；mypy 不支持这种叠法
    # （已知限制，pydantic 官方也建议在此处 ignore），故就地收窄一次。
    @computed_field  # type: ignore[prop-decorator]
    @property
    def supports_image_input(self) -> bool:
        """该模型支不支持图片输入（与 `AgentRead` 同源）。"""
        return settings.supports_image_input(self.model)


class PersonaInstantiateRead(BaseModel):
    """创建结果。

    `truncated` 表示人设正文超出 system prompt 上限被截断；
    `system_prompt_max_chars` 是这次用的上限值（界面把它直接说清楚）。
    """

    agent: PersonaAgentRead
    truncated: bool = False
    system_prompt_max_chars: int


# ---------------------------------------------------------------------------
# 测评
# ---------------------------------------------------------------------------


class PersonaQuestionRead(BaseModel):
    """一道题：题干与两个选项都有中英文。"""

    id: int
    dimension: str
    a_pole: str
    b_pole: str
    question_zh: str
    option_a_zh: str
    option_b_zh: str
    question_en: str
    option_a_en: str
    option_b_en: str


class PersonaQuestionListRead(BaseModel):
    """28 道题的问卷。"""

    questions: list[PersonaQuestionRead]
    total: int


class PersonaScoreRequest(BaseModel):
    """打分请求：`{题号: "A" | "B"}`（题号是字符串的 1-28）。"""

    answers: dict[str, str]

    @field_validator("answers")
    @classmethod
    def _check_answers(cls, value: dict[str, str]) -> dict[str, str]:
        """题号必须是 1-28 的整数，选项必须是 A/B。

        写错的题号当场报错（422），不静默丢弃——否则用户以为答了 28 题，
        实际只有一部分被算了进去。
        """
        for raw_id, choice in value.items():
            try:
                question_id = int(raw_id)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"题号不合法：{raw_id}") from exc
            if not 1 <= question_id <= 28:
                raise ValueError(f"题号不在 1-28 范围内：{question_id}")
            if (choice or "").strip().upper() not in {"A", "B"}:
                raise ValueError(f"第 {question_id} 题的选项只能是 A 或 B，收到 {choice!r}")
        return value


class PersonaScoreRead(BaseModel):
    """打分结果。"""

    code: str
    profile: PersonaRead
    dimensions: PersonaDimensionsRead

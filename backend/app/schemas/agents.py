from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_validator, model_validator

from app.core.config import settings
from app.core.prompt_defaults import DEFAULT_SYSTEM_PROMPT
from app.schemas.common import SensitivityLevel, UtcDatetime


def _check_system_prompt(value: str | None) -> str | None:
    """按运行时上限校验 system prompt 的长度。

    上限不是写死的常量：`settings.system_prompt_limit` 由配置与上下文预算派生，
    运维改配置就生效。静态 `max_length` 会把上限冻在代码里，
    也会让 OpenAPI 文档写着 20000 而实际允许 48000。

    None 放行：`AgentUpdate.system_prompt` 可空，显式传 null 由该模型自己的
    校验拒绝（422）。在这里撞 `len(None)` 会变成 500。
    """
    if value is None:
        return value
    limit = settings.system_prompt_limit
    if len(value) > limit:
        raise ValueError(f"系统提示词超过上限（{limit} 字符），当前 {len(value)} 字符")
    return value


class AgentCreate(BaseModel):
    source: Literal["standard", "eval"] = "standard"
    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    # 上限走运行时校验（见 _check_system_prompt），不在字段上写死。
    system_prompt: str = Field(default=DEFAULT_SYSTEM_PROMPT)
    # 省略时使用 settings.model_name，避免模型名在多处硬编码。
    model: str | None = Field(default=None, max_length=120)
    # 引用的技能名，必须已存在
    skill_names: list[str] = Field(default_factory=list, max_length=20)
    default_knowledge_base_ids: list[str] = Field(default_factory=list, max_length=5)
    # 允许引用的 secret 名；必须是已存在的 secret
    secret_names: list[str] = Field(default_factory=list, max_length=20)
    # 资源级授权属性（ABAC）。owner_id 由服务端按当前身份写入，这里不可指定。
    labels: dict[str, Any] = Field(default_factory=dict)
    # 数据分级上限（V0.5）：超过该级别的数据不允许进入这个 Agent 的上下文。
    sensitivity_cap: SensitivityLevel = "L4"
    # 语义缓存：按 Agent opt-in，默认关。
    semantic_cache_enabled: bool = False

    _check_prompt = field_validator("system_prompt")(_check_system_prompt)


class QuickPromptWrite(BaseModel):
    """写入一条快捷提示（聊天空态的可点问题）。

    只收这四个字段：模板里也是这套形状（见 experts.json）。`icon` / `color`
    是呈现层提示，留空就用默认样式；不做任意 JSON，避免把 Agent 配置当自由存储。
    """

    title: str = Field(min_length=1, max_length=80)
    prompt: str = Field(min_length=1, max_length=2000)
    icon: str = Field(default="", max_length=40)
    color: str = Field(default="", max_length=32)


class QuickPromptRead(BaseModel):
    """一条快捷提示（读取模型，供 Agent 与模板共用）。"""

    title: str
    prompt: str
    icon: str = ""
    color: str = ""


class TemplateSync(BaseModel):
    slug: str = Field(max_length=150)
    locale: Literal["zh", "en"]
    version: str = Field(max_length=16)


class TemplateBaseline(BaseModel):
    """Agent 从模板继承的那份原始配置（snapshot 的 baseline 部分）。

    字段必须**精确**而不是 `dict[str, Any]`：前端的 `Agent.template_state`
    按这套形状声明，后端松散就等于契约两端对不上——类型断言会红，
    生成的 schema.d.ts 也会把这条契约抹掉。
    """

    model_config = ConfigDict(extra="allow")
    description: str | None
    system_prompt: str
    skill_names: list[str]
    tool_names: list[str]
    welcome_message: str | None
    quick_prompts: list[QuickPromptRead]

    @model_validator(mode="before")
    @classmethod
    def _fill_missing(cls, value: Any) -> Any:
        """旧数据可能少几个键：补齐后再校验，别让读取接口 500。"""
        if not isinstance(value, dict):
            return value
        filled = dict(value)
        defaults: dict[str, Any] = {
            "description": None,
            "system_prompt": "",
            "skill_names": [],
            "tool_names": [],
            "welcome_message": None,
            "quick_prompts": [],
        }
        for key, default in defaults.items():
            if filled.get(key) is None:
                filled[key] = default
        return filled


class TemplateState(BaseModel):
    """Agent 与模板的绑定状态：snapshot 的结果，加上之后的工具同步记录。"""

    model_config = ConfigDict(extra="allow")
    slug: str
    locale: str
    version: str
    synced_at: str
    mode: Literal["manual"] = "manual"
    baseline: TemplateBaseline

    @model_validator(mode="before")
    @classmethod
    def _fill_missing(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        filled = dict(value)
        defaults: dict[str, Any] = {
            "slug": "",
            "locale": "zh",
            "version": "",
            "synced_at": "",
            "mode": "manual",
            "baseline": {},
        }
        for key, default in defaults.items():
            if filled.get(key) is None:
                filled[key] = default
        return filled


class ToolSyncPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    packages: list[str] | None = Field(default=None, max_length=50)
    mode: Literal["review", "auto", "pinned"] | None = None
    excluded: list[str] | None = None
    tool_names: list[str] | None = None
    template: TemplateSync | None = None


class ToolSync(ToolSyncPlan):
    revision: str = Field(min_length=16, max_length=64)


class AgentUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    # 上限走运行时校验（见 _check_system_prompt），不在字段上写死。
    system_prompt: str | None = Field(default=None)
    model: str | None = Field(default=None, max_length=120)
    skill_names: list[str] | None = Field(default=None, max_length=20)
    default_knowledge_base_ids: list[str] | None = Field(default=None, max_length=5)
    secret_names: list[str] | None = Field(default=None, max_length=20)
    labels: dict[str, Any] | None = None
    sensitivity_cap: SensitivityLevel | None = None
    # 呈现层：聊天空态的欢迎语与快捷提示。不进版本快照，理由见 Agent 模型注释。
    welcome_message: str | None = Field(default=None, max_length=4000)
    quick_prompts: list[QuickPromptWrite] | None = Field(default=None, max_length=12)
    semantic_cache_enabled: bool | None = None
    directory_guard_enabled: bool | None = None
    local_directory_access: Literal["deny", "read", "edit"] | None = None
    # 只有用户明确重新选择「工作目录」时才刷新授权快照；普通保存不能把旧的
    # read/edit 悄悄续绑到桌面端当前目录上。
    refresh_local_directory_grant: bool = False
    # 人设代号（可运行时切换）。为空 = 无人设；
    # 显式传 null 表示**清掉**人设（这一列在库里可空）。
    # 代号是否存在由服务层校验（不存在 → 422）。
    persona_code: str | None = Field(default=None, max_length=16)
    # 该 Agent 绑定的工具名列表（工具目录 catalog 应用后的结果）。
    # **空列表 = 不额外限制**——不是「一个工具都不能用」：
    # 老 Agent 没绑过工具，但它们照常能用全部已启用工具。
    template_sync: TemplateSync | None = None
    tool_sync: ToolSync | None = None
    tool_scope: Literal["all_allowed", "allowlist", "none"] | None = None
    tool_names: list[str] | None = None

    @field_validator("tool_names")
    @classmethod
    def unique_tool_names(cls, names: list[str] | None) -> list[str] | None:
        return list(dict.fromkeys(names)) if names else names

    _check_prompt = field_validator("system_prompt")(_check_system_prompt)

    @model_validator(mode="after")
    def reject_explicit_nulls(self) -> "AgentUpdate":
        """这几列在库中是 NOT NULL：允许"不传"（保持原值），但不允许显式传 null。

        否则 setattr 会把 None 写进 NOT NULL 列，触发 IntegrityError 的裸 500。
        description / welcome_message 列可空，显式传 null 用以清空，故不在此列。
        """
        for field in (
            "name",
            "system_prompt",
            "model",
            "skill_names",
            "secret_names",
            "labels",
            "quick_prompts",
            "semantic_cache_enabled",
            "tool_names",
            "tool_scope",
            "directory_guard_enabled",
            "local_directory_access",
            "default_knowledge_base_ids",
        ):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} 不可为 null")
        return self


class AgentRead(BaseModel):
    source: Literal["standard", "eval"] = "standard"
    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    description: str | None
    system_prompt: str
    model: str
    skill_names: list[str]
    default_knowledge_base_ids: list[str] = Field(default_factory=list)
    secret_names: list[str]
    # 专家元数据（呈现层）：欢迎语与快捷提示。
    # 没有就是 null / 空列表——普通手建的 Agent 不带这些。
    welcome_message: str | None = None
    quick_prompts: list[QuickPromptRead] = Field(default_factory=list)
    semantic_cache_enabled: bool = False
    directory_guard_enabled: bool = False
    local_directory_access: Literal["deny", "read", "edit"] = "deny"
    # 数据分级上限（V0.5）
    sensitivity_cap: SensitivityLevel = "L4"
    # 当前人设代号（运行时叠加层）。为空 = 无人设。
    persona_code: str | None = None
    # 该 Agent 绑定的工具名列表。空 = 不额外限制。
    tool_names: list[str] = Field(default_factory=list)
    template_state: TemplateState | None = None
    tool_scope: Literal["all_allowed", "allowlist", "none"] = "all_allowed"
    # 资源级授权属性：归属人与自由标签
    owner_id: str | None = None
    labels: dict[str, Any] = Field(default_factory=dict)
    # 自定义头像：没有时前端回退到按 id 生成的 DiceBear 图
    avatar_sha256: str | None = None
    avatar_content_type: str | None = None
    avatar_updated_at: UtcDatetime | None = None
    created_at: UtcDatetime
    updated_at: UtcDatetime

    # pydantic 的 computed_field 必须叠在 property 之上；mypy 不支持这种叠法
    # （已知限制，pydantic 官方也建议在此处 ignore），故就地收窄一次。
    @computed_field  # type: ignore[prop-decorator]
    @property
    def supports_image_input(self) -> bool:
        return settings.supports_image_input(self.model)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def is_eval(self) -> bool:
        return self.source == "eval"


class AgentCapabilityReadinessRead(BaseModel):
    status: Literal["ready", "degraded"]
    active_skills: list[str] = Field(default_factory=list)
    missing_skills: list[str] = Field(default_factory=list)
    disabled_skills: list[str] = Field(default_factory=list)
    available_tools: list[str] = Field(default_factory=list)
    denied_tools: list[str] = Field(default_factory=list)
    unavailable_tools: list[str] = Field(default_factory=list)
    tool_issues: dict[str, str] = Field(default_factory=dict)
    approval_tools: list[str] = Field(default_factory=list)
    missing_secrets: list[str] = Field(default_factory=list)
    tool_scope: Literal["bound", "all_enabled"]


class AgentTemplateRead(BaseModel):
    """模板列表项。不含正文——489 个模板的正文加起来一百多万字。"""

    slug: str
    division: str
    name: str
    description: str
    emoji: str = ""
    color: str = ""
    vibe: str = ""
    # 专家元数据（可选）。配了专家元数据的模板才带这些字段——
    # 前端据此知道「这个角色会带欢迎语 / 快捷提示 / 捆绑技能」。
    welcome_message: str = ""
    quick_prompts: list[QuickPromptRead] = Field(default_factory=list)
    bundled_skills: list[str] = Field(default_factory=list)
    bundled_tools: list[str] = Field(default_factory=list)
    bundled_subagents: list[str] = Field(default_factory=list)
    # 默认专家：会被「添加默认专家」一键装进工作区。
    default_expert: bool = False


class AgentTemplateDetailRead(AgentTemplateRead):
    version: str = ""
    """模板详情，含正文（预览用）。"""

    content: str
    locale: str


class AgentTemplateDivisionRead(BaseModel):
    id: str
    label: str
    icon: str = ""
    color: str = ""


class AgentTemplateListRead(BaseModel):
    templates: list[AgentTemplateRead]
    divisions: list[AgentTemplateDivisionRead]
    locale: str
    total: int


class AgentTemplateInstantiate(BaseModel):
    """从模板创建 Agent。可覆盖名称、描述与模型；技能与密钥按需勾选。"""

    locale: str = Field(default="zh", max_length=16)
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    model: str | None = Field(default=None, max_length=120)
    skill_names: list[str] = Field(default_factory=list, max_length=20)
    secret_names: list[str] = Field(default_factory=list, max_length=20)


class AgentTemplateInstantiateRead(BaseModel):
    """创建结果。`truncated` 表示模板正文超出 system prompt 上限被截断。"""

    agent: AgentRead
    truncated: bool = False
    # 这次用的上限值：界面把「截断到多少字符」直接说清楚。
    system_prompt_max_chars: int = Field(default_factory=lambda: settings.system_prompt_limit)


class AgentTemplateInstallDefaults(BaseModel):
    """一键安装默认专家。只收语言：装哪些由模板库的 `default_expert` 决定。"""

    locale: str = Field(default="zh", max_length=16)


class AgentTemplateDefaultsRead(BaseModel):
    """安装结果：这次新建了哪些、哪些因为同名已存在而跳过。"""

    created: list[AgentRead] = Field(default_factory=list)
    skipped: list[str] = Field(default_factory=list)
    truncated: bool = False


class AgentVersionCreate(BaseModel):
    """手动存一版。label 是给人看的里程碑标记（"上线前""实验版"）。"""

    label: str | None = Field(default=None, max_length=120)


class AgentVersionSummary(BaseModel):
    """版本列表项。

    **刻意不含快照全文**：50 个版本 × 两万字的 prompt 是个不小的响应，
    而列表里用不上正文——要看正文去取详情。

    `is_current` 标出「Agent 现在就是这一版」。回滚不新增版本（回滚是回到
    一个已有的点），所以回滚之后最后一版**不再**是当前状态——没有这个标记，
    用户只能靠猜。
    """

    model_config = ConfigDict(from_attributes=True)
    id: str
    agent_id: str
    version: int
    label: str | None
    source: str
    changed: list[str]
    created_by: str | None
    created_at: UtcDatetime
    is_current: bool = False


class AgentVersionRead(AgentVersionSummary):
    """版本详情：带快照全文。"""

    snapshot: dict[str, Any]


class AgentRestoreResult(BaseModel):
    """回滚结果。必须报告改了哪些字段，否则用户只能自己对比前后两个 Agent。"""

    agent: AgentRead
    restored_version: int
    changed_fields: list[str]
    # 快照里引用、但当前**已停用**的技能：配置恢复了，这几项不会生效。
    # 停用不阻断回滚（那是管理员的选择），但必须让用户看见。
    inactive_skills: list[str] = Field(default_factory=list)


class AgentReleaseCreate(BaseModel):
    """把某一版发到某条通道。

    首次发布必须是 `stable`；`canary` 需要先有稳定版（否则剩余流量无处可去）。
    """

    version_id: str = Field(min_length=1, max_length=36)
    channel: str = Field(default="stable", pattern="^(stable|canary)$")
    traffic_percent: int = Field(default=0, ge=0, le=99)
    label: str | None = Field(default=None, max_length=120)


class AgentReleaseTrafficUpdate(BaseModel):
    """调灰度比例。100 不在这里出现：全量请走 promote。"""

    traffic_percent: int = Field(ge=0, le=99)


class AgentReleaseRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    agent_id: str
    version_id: str
    version: int
    channel: str
    traffic_percent: int
    status: str
    label: str | None
    published_by: str | None
    # 发布时固化的配置副本：读的人能确认「这条发布到底在跑什么」
    snapshot: dict[str, Any]
    created_at: UtcDatetime
    updated_at: UtcDatetime

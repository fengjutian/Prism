from collections.abc import Iterable
from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    model_validator,
)

from app.core.config import settings
from app.schemas.agents import AgentCapabilityReadinessRead as AgentCapabilityReadinessRead
from app.schemas.agents import AgentCreate as AgentCreate
from app.schemas.agents import AgentRead as AgentRead
from app.schemas.agents import AgentReleaseCreate as AgentReleaseCreate
from app.schemas.agents import AgentReleaseRead as AgentReleaseRead
from app.schemas.agents import AgentReleaseTrafficUpdate as AgentReleaseTrafficUpdate
from app.schemas.agents import AgentRestoreResult as AgentRestoreResult
from app.schemas.agents import AgentTemplateDefaultsRead as AgentTemplateDefaultsRead
from app.schemas.agents import AgentTemplateDetailRead as AgentTemplateDetailRead
from app.schemas.agents import AgentTemplateDivisionRead as AgentTemplateDivisionRead
from app.schemas.agents import AgentTemplateInstallDefaults as AgentTemplateInstallDefaults
from app.schemas.agents import AgentTemplateInstantiate as AgentTemplateInstantiate
from app.schemas.agents import AgentTemplateInstantiateRead as AgentTemplateInstantiateRead
from app.schemas.agents import AgentTemplateListRead as AgentTemplateListRead
from app.schemas.agents import AgentTemplateRead as AgentTemplateRead
from app.schemas.agents import AgentUpdate as AgentUpdate
from app.schemas.agents import AgentVersionCreate as AgentVersionCreate
from app.schemas.agents import AgentVersionRead as AgentVersionRead
from app.schemas.agents import AgentVersionSummary as AgentVersionSummary
from app.schemas.agents import QuickPromptRead as QuickPromptRead
from app.schemas.agents import QuickPromptWrite as QuickPromptWrite
from app.schemas.common import SensitivityLevel as SensitivityLevel
from app.schemas.common import UtcDatetime as UtcDatetime
from app.schemas.knowledge import ExternalDocumentSyncResult as ExternalDocumentSyncResult
from app.schemas.knowledge import ExternalDocumentUpsert as ExternalDocumentUpsert
from app.schemas.knowledge import IndexJobRead as IndexJobRead
from app.schemas.knowledge import KnowledgeBaseCreate as KnowledgeBaseCreate
from app.schemas.knowledge import KnowledgeBaseRead as KnowledgeBaseRead
from app.schemas.knowledge import KnowledgeBaseUpdate as KnowledgeBaseUpdate
from app.schemas.knowledge import KnowledgeChunkCorrection as KnowledgeChunkCorrection
from app.schemas.knowledge import KnowledgeChunkPreviewRequest as KnowledgeChunkPreviewRequest
from app.schemas.knowledge import KnowledgeChunkRead as KnowledgeChunkRead
from app.schemas.knowledge import KnowledgeDocumentCounts as KnowledgeDocumentCounts
from app.schemas.knowledge import KnowledgeDocumentCreate as KnowledgeDocumentCreate
from app.schemas.knowledge import KnowledgeDocumentMetadata as KnowledgeDocumentMetadata
from app.schemas.knowledge import KnowledgeDocumentMetadataUpdate as KnowledgeDocumentMetadataUpdate
from app.schemas.knowledge import KnowledgeDocumentRead as KnowledgeDocumentRead
from app.schemas.knowledge import KnowledgeDocumentRename as KnowledgeDocumentRename
from app.schemas.knowledge import KnowledgeDocumentTextRead as KnowledgeDocumentTextRead
from app.schemas.knowledge import KnowledgeDocumentTextUpdate as KnowledgeDocumentTextUpdate
from app.schemas.knowledge import KnowledgeFolderPath as KnowledgeFolderPath
from app.schemas.knowledge import KnowledgeFolderRead as KnowledgeFolderRead
from app.schemas.knowledge import KnowledgeFolderSyncEntry as KnowledgeFolderSyncEntry
from app.schemas.knowledge import KnowledgeFolderSyncResult as KnowledgeFolderSyncResult
from app.schemas.knowledge import KnowledgePassage as KnowledgePassage
from app.schemas.knowledge import KnowledgeSearchDiagnostics as KnowledgeSearchDiagnostics
from app.schemas.knowledge import KnowledgeSearchFilters as KnowledgeSearchFilters
from app.schemas.knowledge import KnowledgeSearchHit as KnowledgeSearchHit
from app.schemas.knowledge import KnowledgeSearchHitDiagnostics as KnowledgeSearchHitDiagnostics
from app.schemas.knowledge import KnowledgeSearchRequest as KnowledgeSearchRequest
from app.schemas.knowledge import KnowledgeSearchResponse as KnowledgeSearchResponse
from app.schemas.knowledge import OcrStatusRead as OcrStatusRead
from app.schemas.workflow import WorkflowAgentRunCreate as WorkflowAgentRunCreate
from app.schemas.workflow import WorkflowApprovalCreate as WorkflowApprovalCreate
from app.schemas.workflow import WorkflowDefinitionCreate as WorkflowDefinitionCreate
from app.schemas.workflow import WorkflowDefinitionRead as WorkflowDefinitionRead
from app.schemas.workflow import WorkflowDefinitionUpdate as WorkflowDefinitionUpdate
from app.schemas.workflow import WorkflowDiagramRead as WorkflowDiagramRead
from app.schemas.workflow import WorkflowExecutionDetailRead as WorkflowExecutionDetailRead
from app.schemas.workflow import WorkflowExecutionRead as WorkflowExecutionRead
from app.schemas.workflow import WorkflowFormCreate as WorkflowFormCreate
from app.schemas.workflow import WorkflowRunCreate as WorkflowRunCreate
from app.schemas.workflow import WorkflowSpecValidateRead as WorkflowSpecValidateRead
from app.schemas.workflow import WorkflowSpecValidateRequest as WorkflowSpecValidateRequest


class Page[T](BaseModel):
    """列表接口的统一分页信封。"""

    items: list[T]
    total: int
    limit: int
    offset: int


def as_read[T: BaseModel](model: type[T], rows: Iterable[Any]) -> list[T]:
    """把一批 ORM 行转成读取模型，专供 `Page[...]` 的 `items` 用。

    路由里写 `Page[AgentRead](items=rows, ...)` 时，`rows` 是 ORM 对象：运行时
    pydantic 会按 `from_attributes` 在构造时转过去，所以从不报错；但类型声明说的
    是 `list[AgentRead]`，等于这层声明没有任何约束力——给 `AgentRead` 加字段、
    改字段名，这些地方都不会有人被提醒。

    转换集中在这里，调用点保持一行：`items=as_read(AgentRead, rows)`。
    """

    return [model.model_validate(row) for row in rows]


class ErrorDetail(BaseModel):
    code: str
    message: str
    request_id: str
    details: Any | None = None


class ErrorEnvelope(BaseModel):
    """错误响应信封，用于 OpenAPI 文档声明。"""

    error: ErrorDetail


class SecretCreate(BaseModel):
    """写入或轮换一个 secret。同名再写一次就是轮换。"""

    name: str = Field(min_length=1, max_length=120, pattern=r"^[A-Za-z][A-Za-z0-9_.-]*$")
    value: str = Field(min_length=1, max_length=65536)


class SecretRead(BaseModel):
    """secret 的元数据。**永远不返回明文**——写进去就只在工具调用时解出来。"""

    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    key_version: int
    created_by: str | None
    created_at: UtcDatetime
    updated_at: UtcDatetime


class TeamMemberWrite(BaseModel):
    """团队成员：一个 Agent + 它擅长什么。"""

    agent_id: str = Field(min_length=1, max_length=36)
    role: str = Field(default="", max_length=120)
    description: str = Field(default="", max_length=2000)


class TeamCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)
    supervisor_agent_id: str = Field(min_length=1, max_length=36)
    members: list[TeamMemberWrite] = Field(min_length=1, max_length=8)
    max_concurrency: int = Field(default=4, ge=1, le=8)
    max_runs_per_batch: int = Field(default=16, ge=1, le=64)
    token_budget_per_batch: int | None = Field(default=None, ge=1)
    cost_budget_micros_per_batch: int | None = Field(default=None, ge=1)
    aggregation_strategy: str = Field(default="coordinator", pattern="^(coordinator|consensus|review)$")


class TeamUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    supervisor_agent_id: str | None = Field(default=None, min_length=1, max_length=36)
    members: list[TeamMemberWrite] | None = Field(default=None, min_length=1, max_length=8)
    max_concurrency: int | None = Field(default=None, ge=1, le=8)
    max_runs_per_batch: int | None = Field(default=None, ge=1, le=64)
    token_budget_per_batch: int | None = Field(default=None, ge=1)
    cost_budget_micros_per_batch: int | None = Field(default=None, ge=1)
    aggregation_strategy: str | None = Field(default=None, pattern="^(coordinator|consensus|review)$")


class TeamMemberRead(BaseModel):
    agent_id: str
    name: str
    role: str
    description: str


class TeamRead(BaseModel):
    id: str
    name: str
    description: str
    supervisor_agent_id: str
    supervisor_name: str
    members: list[TeamMemberRead]
    max_concurrency: int
    max_runs_per_batch: int
    token_budget_per_batch: int | None
    cost_budget_micros_per_batch: int | None
    aggregation_strategy: str
    created_at: UtcDatetime
    updated_at: UtcDatetime


class TeamRun(BaseModel):
    """向团队协调者发一条消息。不给 conversation_id 时新建团队会话。"""

    message: str = Field(min_length=1, max_length=20000)
    conversation_id: str | None = Field(default=None, max_length=36)


class ConversationCreate(BaseModel):
    title: str = Field(default="New conversation", max_length=200)
    # ask / plan / craft；缺省用服务端默认值（craft）
    mode: str | None = Field(default=None, pattern="^(ask|plan|craft)$")
    # 会话级模型覆盖；缺省表示跟随 Agent
    model: str | None = Field(default=None, max_length=120)
    # 会话绑定的知识库；最多 5 个，服务端会校验它们属于当前租户
    knowledge_base_ids: list[str] = Field(default_factory=list, max_length=5)
    knowledge_filters: KnowledgeDocumentMetadata = Field(default_factory=KnowledgeDocumentMetadata)
    # 从任务入口创建时带上模板 id；服务端据此建立任务级预算。
    task_template_id: str | None = Field(default=None, max_length=64)


class ConversationUpdate(BaseModel):
    """PATCH 语义：只改发过来的字段；显式 null 一律拒绝。

    `model` 要「取消覆盖、回到跟随 Agent」时传空串——沿用与 `mode` 一样的
    「不发就不改」约定，但不接受 null，避免「没传」和「清空」在 JSON 里同义。
    """

    title: str | None = Field(default=None, min_length=1, max_length=200)
    mode: str | None = Field(default=None, pattern="^(ask|plan|craft)$")
    model: str | None = Field(default=None, max_length=120)
    knowledge_base_ids: list[str] | None = Field(default=None, max_length=5)
    knowledge_filters: KnowledgeDocumentMetadata | None = None

    @model_validator(mode="after")
    def reject_explicit_nulls(self):
        for name in ("title", "mode", "model", "knowledge_base_ids", "knowledge_filters"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} 不能显式设为 null")
        return self


class ChannelInboundMessage(BaseModel):
    agent_id: str
    text: str = Field(min_length=1, max_length=30000)
    # 外部平台里的用户标识（例如钉钉的 staffId）；同一个人会落在同一个会话
    external_user_id: str = Field(min_length=1, max_length=120)
    channel: str = Field(default="webhook", min_length=1, max_length=40)
    # 指定会话可跳过绑定（用于外部系统自己管理会话）
    conversation_id: str | None = None


class ChannelInboundResult(BaseModel):
    conversation_id: str
    run_id: str
    reply: str


class ConversationForkRequest(BaseModel):
    # 不传表示整段分叉；传入则复制到这条消息为止（含）
    up_to_message_id: str | None = None
    title: str | None = Field(default=None, min_length=1, max_length=200)


class ConversationForkResult(BaseModel):
    conversation: "ConversationRead"
    messages: int


class ConversationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    agent_id: str
    title: str
    mode: str
    # 会话级模型覆盖；null 表示跟随 Agent
    model: str | None = None
    # 会话绑定的知识库 id（已按租户校验）
    knowledge_base_ids: list[str] = Field(default_factory=list)
    knowledge_filters: KnowledgeDocumentMetadata = Field(default_factory=KnowledgeDocumentMetadata)
    # 团队会话：非空表示这个会话由某个团队协调（见 docs/features/agents/team-collaboration.md）
    team_id: str | None = None
    # 会话累积的数据级别（V0.5）：只升不降，决定后续轮次的外发上限。
    sensitivity: SensitivityLevel = "L1"
    created_at: UtcDatetime
    updated_at: UtcDatetime


CHAT_ATTACHMENT_MAX_BYTES = 1024 * 1024
CHAT_ATTACHMENT_MAX_FILES = 3
MESSAGE_MAX_CHARS = 30000


class MessageAttachment(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    data_base64: str = Field(min_length=1, max_length=4 * ((CHAT_ATTACHMENT_MAX_BYTES + 2) // 3))


class MessageCreate(BaseModel):
    content: str = Field(max_length=MESSAGE_MAX_CHARS)
    attachments: list[MessageAttachment] = Field(default_factory=list, max_length=CHAT_ATTACHMENT_MAX_FILES)
    artifact_ids: list[str] = Field(default_factory=list, max_length=5)
    # 本轮的临时模式覆盖，不改变会话上的粘性设置
    mode: str | None = Field(default=None, pattern="^(ask|plan|craft)$")

    @model_validator(mode="after")
    def require_content_or_attachments(self):
        if not self.content and not self.attachments and not self.artifact_ids:
            raise ValueError("Content or attachments are required")
        return self


class MessageCitation(BaseModel):
    label: str
    base_id: str
    document_id: str
    document: str
    chunk_id: str
    seq: int


class MessageAttachmentRead(BaseModel):
    """消息附件元数据；原始文件走下载接口，不在这里塞 base64。"""

    id: str
    filename: str
    bytes: int
    chars: int
    content_type: str = ""
    has_original: bool = False


class VerificationSummary(BaseModel):
    outcome: str
    risk: str
    attempts: int
    checked: int
    supported: int
    sources: list[str]


class MessageRead(BaseModel):
    verification: VerificationSummary | None = None
    model_config = ConfigDict(from_attributes=True)
    id: str
    conversation_id: str
    role: str
    content: str
    reasoning: str = ""
    citations: list[MessageCitation] = Field(default_factory=list)
    attachments: list[MessageAttachmentRead] = Field(default_factory=list)
    created_at: UtcDatetime


class SendMessageResponse(BaseModel):
    # run_id 用于串联一次 Agent 运行的所有日志/事件；V0.2 起会落库为 Run 表。
    run_id: str
    user_message: MessageRead
    assistant_message: MessageRead

    @classmethod
    def from_orm_messages(cls, *, run_id: str, user_message: Any, assistant_message: Any) -> "SendMessageResponse":
        """用 ORM 的 `Message` 行构造响应。

        路由里拿到的是 ORM 对象，而这两个字段声明的是 `MessageRead`。直接塞进去
        运行时能过（FastAPI 的 `response_model` 会用 `from_attributes` 转），
        但类型是假的：字段声明等于没有约束力。集中在这里转一次，调用点保持
        「给什么就是什么」的字面意思，也顺便统一了转换口径。
        """
        return cls(
            run_id=run_id,
            user_message=MessageRead.model_validate(user_message),
            assistant_message=MessageRead.model_validate(assistant_message),
        )


# ---------------------------------------------------------------------------
# V0.2 工具层
# ---------------------------------------------------------------------------

TOOL_NAME_PATTERN = r"^[a-z][a-z0-9_.-]{1,63}$"


def _empty_object_schema() -> dict[str, Any]:
    # 没声明参数的工具，默认不接受任何参数（安全默认）。
    return {"type": "object", "additionalProperties": False}


class ToolCreate(BaseModel):
    name: str = Field(min_length=2, max_length=64, pattern=TOOL_NAME_PATTERN)
    description: str = Field(default="", max_length=2000)
    input_schema: dict[str, Any] = Field(default_factory=_empty_object_schema)
    # 可选的返回值 JSON Schema；Code Mode 用它生成返回类型存根，不做运行时校验。
    output_schema: dict[str, Any] | None = None
    permissions: list[str] = Field(default_factory=list, max_length=20)
    timeout_seconds: float = Field(default=10.0, gt=0, le=60)
    execution_type: Literal["builtin", "mcp", "executor", "plugin"] = "builtin"
    # execution_type=mcp 时形如 {"server": "echo", "tool": "echo"}；
    # execution_type=executor 时形如 {"runtime": "shell", "image": "python:3.12-slim"}，
    # 命令必须来自调用参数（config 里不允许携带命令）；
    # execution_type=plugin 时形如 {"plugin": "word_count"}——只有插件名，
    # 插件的位置与命令行由运维放在插件目录里，接口不碰。
    config: dict[str, Any] | None = None
    enabled: bool = True
    # 声明该工具没有副作用；ask / plan 模式下只有只读工具对模型可见
    read_only: bool = False
    # 每次调用前都需要人工审批（HITL）
    requires_approval: bool = False
    # 审批链；非空时即使 requires_approval=False 也要求审批
    approval_flow_id: str | None = None


class ToolUpdate(BaseModel):
    description: str | None = Field(default=None, max_length=2000)
    output_schema: dict[str, Any] | None = None
    permissions: list[str] | None = Field(default=None, max_length=20)
    timeout_seconds: float | None = Field(default=None, gt=0, le=60)
    enabled: bool | None = None
    read_only: bool | None = None
    requires_approval: bool | None = None
    approval_flow_id: str | None = None


class ToolRead(BaseModel):
    category: str | None = None
    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    description: str
    input_schema: dict[str, Any]
    output_schema: dict[str, Any] | None = None
    permissions: list[str]
    timeout_seconds: float
    execution_type: str
    config: dict[str, Any] | None = None
    enabled: bool
    read_only: bool = False
    requires_approval: bool = False
    approval_flow_id: str | None = None
    # 平台内建且没有规则命中时默认放行（见 policy.DEFAULT_ALLOWED_TOOLS）
    default_allowed: bool = False
    created_at: UtcDatetime
    updated_at: UtcDatetime


class McpSyncResult(BaseModel):
    """同步 MCP 服务器的结果：注册成功的工具与跳过的原因。"""

    server: str
    registered: list[ToolRead] = Field(default_factory=list)
    skipped: list[str] = Field(default_factory=list)


class PluginUi(BaseModel):
    """插件的界面声明。

    `renderer` 指向前端内置渲染器之一；`entry` 是插件自带的预构建前端入口
    （相对插件目录，由后端按路径白名单解析后下发给前端加载）。
    """

    renderer: str = ""
    entry: str = ""


class PluginAppRead(BaseModel):
    """一个插件侧栏应用。入口只能是同源 ui/ 子树下的 ESM。"""

    id: str
    name: str
    labels: dict[str, str] = Field(default_factory=dict)
    description: str = ""
    icon: str = ""
    entry: str = ""
    entry_url: str = ""
    permission: str = "read"
    order: int = 100
    plugin: str = ""
    version: str = ""


class PluginConfigFieldRead(BaseModel):
    """插件声明的一个「每 Agent 配置」字段。

    `type` 的取值由插件清单校验限定（plugins.CONFIG_FIELD_TYPES），这里用
    Literal 把契约写死，前端就能直接拿到联合类型而不是任意 string。
    """

    name: str
    type: Literal["text", "number", "boolean", "select"]
    label: str
    required: bool = False
    default: Any = None
    options: list[str] = Field(default_factory=list)
    max_length: int = 2000


class MarketPluginRead(BaseModel):
    """插件市场里的一个条目。"""

    id: str
    name: str
    title: str
    description: str
    summary: str
    version: str
    kind: Literal["tool", "skill", "hook"] = "tool"
    author: str
    category: str
    group: str = ""
    tags: list[str] = Field(default_factory=list)
    icon: str
    permissions: list[str] = Field(default_factory=list)
    read_only: bool = False
    renderer: str = ""
    ui_entry: str = ""
    # 详情页要用：工具的入参契约、是否需要人工审批、钩子订阅的事件。
    input_schema: dict[str, Any] = Field(default_factory=dict)
    requires_approval: bool = False
    hooks: list[str] = Field(default_factory=list)
    config_fields: list[PluginConfigFieldRead] = Field(default_factory=list)
    skills: list[str] = Field(default_factory=list)
    # 是否已经装进插件目录
    installed: bool = False
    # 已安装的版本（没装就是空串）与「市场版本算不算升级」
    installed_version: str = ""
    upgrade_available: bool = False


class PluginRead(BaseModel):
    """一个已发现的插件。`installed` 表示本租户是否已经把它注册成工具。"""

    name: str
    description: str
    version: str
    kind: Literal["tool", "skill", "hook"] = "tool"
    icon: str = ""
    group: str = ""
    input_schema: dict[str, Any]
    permissions: list[str]
    timeout_seconds: float
    read_only: bool
    requires_approval: bool
    config_fields: list[PluginConfigFieldRead] = Field(default_factory=list)
    skills: list[str] = Field(default_factory=list)
    installed: bool = False
    ui: PluginUi = Field(default_factory=PluginUi)
    apps: list[PluginAppRead] = Field(default_factory=list)
    # v3 多组件包：工具条目带组件 id，包 id 放在 package；v2 两个字段都是空串。
    package: str = ""
    component: str = ""


class PluginConfigRead(BaseModel):
    """某个 Agent 对某个插件工具的配置。`fields` 是插件声明，`config` 是值。"""

    tool_name: str
    agent_id: str
    fields: list[PluginConfigFieldRead] = Field(default_factory=list)
    config: dict[str, Any] = Field(default_factory=dict)


class PluginConfigWrite(BaseModel):
    """提交一份配置值。字段集合必须与插件清单的 config_fields 对得上。"""

    config: dict[str, Any] = Field(default_factory=dict)


class PluginSkillImportRead(BaseModel):
    """从 kind=skill 插件导入技能的结果。"""

    plugin: str
    imported: list[str] = Field(default_factory=list)


class PluginHookBindingRead(BaseModel):
    """本租户对某个钩子插件的启用记录。"""

    plugin_name: str
    events: list[str] = Field(default_factory=list)
    enabled: bool = True


class PluginHookListRead(BaseModel):
    """钩子视图：已启用的 + 宿主上可用的。"""

    bindings: list[PluginHookBindingRead] = Field(default_factory=list)
    available: list[str] = Field(default_factory=list)


class PluginHookBind(BaseModel):
    """启用钩子时订阅的事件；为空表示按插件清单的声明全订。"""

    events: list[str] | None = None


class PolicyRuleCreate(BaseModel):
    # 为空表示全局规则
    agent_id: str | None = None
    # 具体工具名，或 "*" 表示任意工具
    tool_name: str = Field(min_length=1, max_length=120)
    effect: Literal["allow", "deny"]
    priority: int = Field(default=100, ge=0, le=10000)
    # 覆盖工具上的审批链
    approval_flow_id: str | None = None
    note: str | None = Field(default=None, max_length=500)


class PolicyRuleRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    agent_id: str | None
    tool_name: str
    effect: str
    priority: int
    enabled: bool
    approval_flow_id: str | None = None
    note: str | None
    created_at: UtcDatetime


class ToolInvokeRequest(BaseModel):
    arguments: dict[str, Any] = Field(default_factory=dict)
    conversation_id: str | None = None


class ArtifactPreviewRead(BaseModel):
    """产物的在线预览（当前支持 Word 文档转 Markdown）。"""

    artifact_id: str
    filename: str
    # 源格式（小写扩展名，不含点）
    format: str
    # 转出来的 Markdown 正文
    markdown: str


class ToolArtifactRead(BaseModel):
    """隔离执行器产物索引。文件内容通过下载接口获取。"""

    model_config = ConfigDict(from_attributes=True)
    id: str
    invocation_id: str
    run_id: str
    tool_name: str
    path: str
    size_bytes: int
    sha256: str
    sensitivity: SensitivityLevel = "L1"
    created_at: UtcDatetime


class ToolInvokeResponse(BaseModel):
    run_id: str
    invocation_id: str
    tool_name: str
    status: str  # succeeded | denied | failed | pending_approval
    allowed: bool
    reason: str
    result: dict[str, Any] | None = None
    error_code: str | None = None
    error_message: str | None = None
    # status=pending_approval 时给出待审批记录的 id，其余情况为 null
    approval_id: str | None = None
    # 只有 executor 工具会产生；按路径排序
    artifacts: list[ToolArtifactRead] = Field(default_factory=list)


class ToolInvocationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    run_id: str
    agent_id: str | None
    conversation_id: str | None
    tool_name: str
    arguments: dict[str, Any]
    result: dict[str, Any] | None
    status: str
    error_code: str | None
    error_message: str | None
    started_at: UtcDatetime
    finished_at: UtcDatetime | None


class MemoryCreate(BaseModel):
    content: str = Field(min_length=1, max_length=1000)
    # 为空表示租户级记忆（所有 Agent 可见）
    agent_id: str | None = None
    tags: list[str] = Field(default_factory=list, max_length=10)
    source_conversation_id: str | None = None
    sensitivity: SensitivityLevel | None = None


class MemoryConsolidateRequest(BaseModel):
    agent_id: str | None = None
    dry_run: bool = True


class MemoryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    agent_id: str | None = None
    content: str
    tags: list[str] = Field(default_factory=list)
    source_conversation_id: str | None = None
    sensitivity: SensitivityLevel = "L1"
    created_at: UtcDatetime
    updated_at: UtcDatetime


class MemoryCandidateRead(BaseModel):
    """提炼候选（L1）：等待晋升或丢弃。"""

    id: str
    title: str
    assertion: str
    quote: str
    status: str
    confidence: str
    importance: str
    subject: str
    created_at: UtcDatetime


class MemoryEvidenceRead(BaseModel):
    id: str
    content: str
    event_type: str
    timestamp: UtcDatetime


class MemoryDetailRead(BaseModel):
    """一条记忆的完整证据链（L2 + L0）。"""

    id: str
    content: str
    quote: str
    confidence: str
    importance: str
    occurred_at: UtcDatetime
    created_at: UtcDatetime
    agent_id: str | None = None
    tags: list[str] = Field(default_factory=list)
    sensitivity: str = "L1"
    source_conversation_id: str | None = None
    evidence: list[MemoryEvidenceRead] = Field(default_factory=list)


class MemoryTokenCreate(BaseModel):
    label: str = Field(default="terminal", max_length=120)
    read_only: bool = True


class MemoryTokenRead(BaseModel):
    id: str
    label: str
    prefix: str
    read_only: bool
    created_at: UtcDatetime
    revoked_at: UtcDatetime | None = None


class MemoryTokenCreated(MemoryTokenRead):
    """创建时额外返回一次明文。"""

    token: str


class ApprovalPending(BaseModel):
    """运行停下等待人工审批（HTTP 202）。"""

    run_id: str
    approval_id: str
    tool: str
    status: str = "waiting_approval"
    # 多级审批：当前等待第几步 / 共几步；单步审批时都是 1
    step: int = 1
    total_steps: int = 1
    step_title: str | None = None
    expires_at: UtcDatetime | None = None


class ApprovalDecisionRead(BaseModel):
    """某一级审批的结论。"""

    model_config = ConfigDict(from_attributes=True)
    step: int
    actor: str
    decision: str
    comment: str | None = None
    created_at: UtcDatetime


class ToolApprovalRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    run_id: str
    invocation_id: str | None = None
    agent_id: str | None = None
    conversation_id: str | None = None
    tool_name: str
    call_id: str | None = None
    arguments: dict[str, Any]
    flow_id: str | None = None
    # 创建时的流程快照；单步审批为一条默认步骤
    steps: list[dict] = Field(default_factory=list)
    current_step: int = 0
    total_steps: int = 1
    current_step_title: str | None = None
    status: str
    decided_by: str | None = None
    reason: str | None = None
    created_at: UtcDatetime
    decided_at: UtcDatetime | None = None
    expires_at: UtcDatetime | None = None
    # 只有详情接口会填充；列表接口为空（避免 N+1）
    decisions: list[ApprovalDecisionRead] = Field(default_factory=list)


class ApprovalDecision(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


class ApprovalAnswerItem(BaseModel):
    """一个问题的回答。question 原样回显给模型，answer 是用户的输入。"""

    question: str = Field(min_length=1, max_length=500)
    answer: str = Field(default="", max_length=4000)


class ApprovalAnswer(BaseModel):
    """回答 `ask_user_question`：答案会作为那次工具调用的结果回灌给模型。"""

    answers: list[ApprovalAnswerItem] = Field(min_length=1, max_length=8)
    reason: str | None = Field(default=None, max_length=500)


# ---------------------------------------------------------------- 审批链


class ApprovalFlowStepInput(BaseModel):
    title: str = Field(default="", max_length=120)
    required_roles: list[str] = Field(default_factory=list, max_length=10)
    required_user_ids: list[str] = Field(default_factory=list, max_length=100)


class ApprovalFlowCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=1000)
    enabled: bool = True
    # 至少一步；顺序即审批顺序
    steps: list[ApprovalFlowStepInput] = Field(min_length=1, max_length=20)


class ApprovalFlowUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=1000)
    enabled: bool | None = None
    # 给了就整体替换步骤
    steps: list[ApprovalFlowStepInput] | None = Field(default=None, min_length=1, max_length=20)


class ApprovalFlowStepRead(BaseModel):
    seq: int
    title: str
    required_roles: list[str] = Field(default_factory=list)
    required_user_ids: list[str] = Field(default_factory=list)


class ApprovalFlowRead(BaseModel):
    id: str
    name: str
    description: str | None
    enabled: bool
    steps: list[ApprovalFlowStepRead] = Field(default_factory=list)
    created_at: UtcDatetime
    updated_at: UtcDatetime


class CronJobCreate(BaseModel):
    name: str = Field(default="scheduled job", min_length=1, max_length=120)
    prompt: str = Field(min_length=1, max_length=30000)
    # 标准 5 段 cron（分 时 日 月 周），UTC；也支持 @daily 等别名
    schedule: str = Field(min_length=1, max_length=120)
    conversation_id: str | None = None
    enabled: bool = True


class CronJobUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    prompt: str | None = Field(default=None, min_length=1, max_length=30000)
    schedule: str | None = Field(default=None, min_length=1, max_length=120)
    conversation_id: str | None = None
    enabled: bool | None = None


class CronJobRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    agent_id: str
    conversation_id: str | None = None
    name: str
    prompt: str
    schedule: str
    enabled: bool
    next_run_at: UtcDatetime
    last_run_at: UtcDatetime | None = None
    last_status: str | None = None
    last_error: str | None = None
    created_at: UtcDatetime
    updated_at: UtcDatetime


class AuditLogRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    run_id: str | None
    request_id: str | None
    actor: str
    action: str
    resource: str
    decision: str | None
    reason: str | None
    detail: dict[str, Any] | None
    created_at: UtcDatetime


class NetworkEgressEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    audit_log_id: str | None
    run_id: str | None
    invocation_id: str | None
    agent_id: str | None
    tool_name: str | None
    job_id: str | None
    event_time: str | None
    protocol: str | None
    method: str | None
    host: str | None
    port: int | None
    reason: str | None
    created_at: UtcDatetime


class EgressCommandRuleCreate(BaseModel):
    tool_name: str = Field(min_length=1, max_length=120)
    command_prefix: str = Field(min_length=1, max_length=512)
    allowlist: list[str] = Field(min_length=1)
    enabled: bool = True


class EgressCommandRuleUpdate(BaseModel):
    allowlist: list[str] | None = None
    enabled: bool | None = None


class EgressCommandRuleRead(BaseModel):
    id: str
    tool_name: str
    command_prefix: str
    allowlist: list[str]
    enabled: bool
    created_at: UtcDatetime
    updated_at: UtcDatetime


class EgressCommandRulesRead(BaseModel):
    items: list[EgressCommandRuleRead] = Field(default_factory=list)


class AuditVerifyResult(BaseModel):
    """哈希链校验结果。"""

    valid: bool
    # 已校验的链接行数
    checked: int
    # 引入哈希链之前写入的历史行（未链接，不影响结论）
    legacy: int = 0
    # 首个断裂点的 seq（如果有）
    broken_at: int | None = None
    reason: str | None = None
    # ---- 外部锚定（未配置锚点时保持默认值，向后兼容）----
    # 已锚定的最新 seq；None 表示从未锚定
    anchored_seq: int | None = None
    anchor_count: int = 0
    # 锚点表自身（prev_anchor_hash 链）是否自洽
    anchors_valid: bool = True
    # 未成功发布到外部介质的锚点条数
    anchors_pending: int = 0
    anchor_broken_at: int | None = None


class AuditAnchorRead(BaseModel):
    """一条锚定记录。"""

    model_config = ConfigDict(from_attributes=True)
    id: str
    seq: int
    entry_hash: str
    prev_anchor_hash: str | None
    anchor_hash: str
    backend: str
    external_ref: str
    status: str
    error: str | None
    actor: str
    created_at: UtcDatetime
    published_at: UtcDatetime | None


class AgentToolRead(BaseModel):
    """某个 Agent 视角下的工具可用性（注册状态 + 策略裁决）。"""

    name: str
    description: str
    execution_type: str
    enabled: bool
    allowed: bool
    reason: str
    policy_blocked: bool = False
    shell_mode: Literal["disabled", "isolated", "workspace", "local", "native"] | None = None
    shell_runtime: Literal["node", "python"] | None = None


# ---------------------------------------------------------------------------
# 认证
# ---------------------------------------------------------------------------


class ApiKeyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    role: Literal["admin", "developer", "viewer"] = "viewer"
    # 仅在为**其他租户**发密钥时需要显式指定；默认落在调用者所在租户
    tenant_id: str | None = Field(default=None, max_length=36)
    # 绑到哪个**人**（users.id）。不给就自动建一个 `api_key:<key_id>` 的人档案，
    # 这样这把密钥背后始终有一个人，偏好才有归属。
    user_id: str | None = Field(default=None, max_length=36)


class ApiKeyUpdate(BaseModel):
    enabled: bool | None = None
    # 改绑到另一个已存在的人。偏好跟着人走。
    user_id: str | None = Field(default=None, max_length=36)


class ApiKeyRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    key_prefix: str
    role: str
    enabled: bool
    # 这把密钥代表的人（users.id）
    user_id: str | None = None
    created_at: UtcDatetime
    last_used_at: UtcDatetime | None


class ApiKeyCreated(ApiKeyRead):
    """创建响应：明文密钥只在这里出现一次。"""

    api_key: str


class MeRead(BaseModel):
    """当前身份，供前端决定显示哪些操作（真正的校验仍在服务端）。"""

    key_id: str
    name: str
    role: str
    permissions: list[str]
    # api_key / oidc / none
    auth_method: str = "api_key"
    # 平台超管：装插件（= 把可执行代码放到服务端）这类操作只给它。
    platform_admin: bool = False
    # 代操作：非空表示当前请求正代表这个平台超管（tenant_id 是目标租户）。
    impersonator: str = ""
    impersonation_mode: str = ""
    # system prompt 的字符上限：前端输入框按它设 maxLength，
    # 免得用户能写进去却存不回来（存不回来的提示比写不进去更让人火大）。
    system_prompt_max_chars: int = Field(default_factory=lambda: settings.system_prompt_limit)


# ---------------------------------------------------------------------------
# Run / RunEvent
# ---------------------------------------------------------------------------


class RunRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    agent_id: str | None
    conversation_id: str | None
    key_id: str | None
    status: str
    model: str | None
    # 这次运行实际生效的发布（为空表示没走发布，用的是 Agent 当前配置）
    release_id: str | None = None
    iterations: int
    tool_calls: int
    prompt_chars: int
    answer_chars: int
    # token 口径：模型上报才写数，没上报是 null（不是 0）
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    error_code: str | None
    error_message: str | None
    started_at: UtcDatetime
    finished_at: UtcDatetime | None


class RunEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    run_id: str
    seq: int
    type: str
    payload: dict[str, Any]
    created_at: UtcDatetime


# ---------------------------------------------------------------------------
# GoalPlan
# ---------------------------------------------------------------------------


class GoalPlanRead(BaseModel):
    """目标计划的摘要。列表页用它，不必反序列化整份计划。"""

    model_config = ConfigDict(from_attributes=True)
    plan_id: str
    goal: str
    status: str
    # 当前归属的会话：交接后指向新会话。
    conversation_id: str | None
    # 最初产生这份计划的会话，交接后也不变。
    origin_conversation_id: str | None
    run_id: str | None
    agent_id: str | None
    stage_total: int
    stage_passed: int
    handoff_from: str | None
    handoffs: int
    created_at: UtcDatetime
    updated_at: UtcDatetime


class GoalPlanDetail(GoalPlanRead):
    """计划详情：本体 + 交接包。"""

    plan: dict[str, Any]
    handoff: dict[str, Any]


class GoalPlanHandoffCreate(BaseModel):
    """把计划交给另一个会话。"""

    conversation_id: str = Field(min_length=1, max_length=36)


class GoalPlanHandoffRead(BaseModel):
    """交接包：新会话据此继承目标、已确认成果、未完成步骤和限制。"""

    plan_id: str
    goal: str
    status: str
    # 已确认的成果（带证据）：新会话不要重复这些写入。
    confirmed: list[dict[str, Any]]
    # 还没做完的阶段。
    remaining: list[dict[str, Any]]
    # 任务树里还没做完的节点。
    remaining_tasks: list[dict[str, Any]]
    limits: dict[str, int]
    next_stage: dict[str, Any] | None
    origin_conversation_id: str | None
    conversation_id: str | None
    handoffs: int
    from_conversation_id: str | None = None
    to_conversation_id: str | None = None


# ---------------------------------------------------------------------------
# Skill
# ---------------------------------------------------------------------------


class SkillCreate(BaseModel):
    # 复用工具名的字符集约束，保持命名一致
    name: str = Field(min_length=2, max_length=64, pattern=TOOL_NAME_PATTERN)
    description: str = Field(default="", max_length=2000)
    instructions: str = Field(min_length=1, max_length=20000)
    enabled: bool = True


class SkillUpdate(BaseModel):
    description: str | None = Field(default=None, max_length=2000)
    instructions: str | None = Field(default=None, min_length=1, max_length=20000)
    enabled: bool | None = None


class SkillImport(BaseModel):
    markdown: str = Field(min_length=1, max_length=26000)


class SkillRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    description: str
    instructions: str
    enabled: bool
    # 空 = 手工创建/单文件导入；"hub:<entry_id>" = 市场技能包；"builtin:<name>" = 平台内置技能。
    package_source: str = ""
    # 资源文件目录（相对 artifact 根目录）；空 = 没有资源。
    package_dir: str = ""
    created_at: UtcDatetime
    updated_at: UtcDatetime


class SkillPackageRead(BaseModel):
    """已安装的技能包条目（技能 + 它的资源文件）。"""

    id: str
    name: str
    description: str
    instructions: str
    enabled: bool
    package_source: str = ""
    package_dir: str = ""
    # 资源文件清单（相对资源目录的路径）。空 = 该包没带资源。
    resources: list[str] = Field(default_factory=list)
    created_at: UtcDatetime
    updated_at: UtcDatetime


class SkillHubEntryRead(BaseModel):
    """SkillHub 里的一个技能包条目。

    `installed` 是**当前租户**是否已经装上它——hub 是全局共享的，
    但「装没装」是租户自己的事。
    """

    id: str
    name: str
    description: str
    resources: list[str] = Field(default_factory=list)
    installed: bool = False


class AgentRef(BaseModel):
    """只带 id 与名字的 Agent 引用（用于「谁在用这个技能」这类清单）。"""

    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str


class SkillReferencesRead(BaseModel):
    """技能的引用者清单。

    技能名在 Agent 上是**字符串引用**而不是外键，所以「删不掉」这件事
    必须能被界面提前看见，而不是等用户点了删除才吃一个 409。
    """

    skill: str
    agents: list[AgentRef] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# 斜杠命令
# ---------------------------------------------------------------------------


class SlashCommandRead(BaseModel):
    """一条斜杠命令的元信息。

    `action` 告诉调用方这条命令**在哪儿执行**：`client` 的在浏览器里就地
    执行（不发请求），`server` 的要回服务端取数据。
    """

    name: str
    command: str
    aliases: list[str] = Field(default_factory=list)
    usage: str
    description: str
    category: str
    action: str
    handler: str


class SlashCommandListRead(BaseModel):
    commands: list[SlashCommandRead] = Field(default_factory=list)


class SlashExecuteRequest(BaseModel):
    """执行一条服务端斜杠命令。"""

    command: str = Field(min_length=1, max_length=64)
    args: str = Field(default="", max_length=500)
    conversation_id: str | None = Field(default=None, max_length=36)


class SlashExecuteResult(BaseModel):
    """命令的执行结果。

    `content` 是给人看的正文，`data` 是给程序用的结构化结果——
    两个都要：正文让人不用解析，结构化结果让界面能进一步处理。
    """

    command: str
    title: str
    content: str
    data: dict[str, Any] | None = None


# ---------------------------------------------------------------------------
# 租户与成员
# ---------------------------------------------------------------------------

TENANT_ID_PATTERN = r"^[a-z][a-z0-9-]{1,35}$"


class TenantCreate(BaseModel):
    id: str = Field(min_length=2, max_length=36, pattern=TENANT_ID_PATTERN)
    name: str = Field(min_length=1, max_length=120)


class TenantRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    status: str
    created_at: UtcDatetime


class MembershipCreate(BaseModel):
    # 与 Principal.key_id 对齐，例如 oidc:user-1
    subject: str = Field(min_length=1, max_length=200)
    role: Literal["admin", "developer", "viewer"] = "viewer"
    # 成员可读的数据级别上限（V0.5）。默认 L4（不限制）。
    max_sensitivity: SensitivityLevel = "L4"


class MembershipUpdate(BaseModel):
    role: Literal["admin", "developer", "viewer"]
    max_sensitivity: SensitivityLevel | None = None


class MembershipRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    subject: str
    role: str
    max_sensitivity: SensitivityLevel = "L4"
    created_at: UtcDatetime


class UsageOverviewRead(BaseModel):
    """窗口内的总量指标。"""

    days: int
    runs: int
    succeeded: int
    failed: int
    running: int
    tool_calls: int
    prompt_chars: int
    answer_chars: int
    errors: int
    avg_duration_ms: int
    # token 口径：模型上报才计入
    prompt_tokens: int = 0
    completion_tokens: int = 0
    # 上报了 token 的运行数与占比——token 合计的覆盖范围
    runs_with_usage: int = 0
    usage_coverage: float = 0.0
    # 金额口径：token 已上报且价格表命中的运行才计入（微单位，1e-6 币种单位）
    cost_micros: int = 0
    runs_with_cost: int = 0
    cost_coverage: float = 0.0
    currency: str = "USD"
    # 活跃维度数，方便一眼看出「用了几套东西」
    agents: int
    models: int
    tools: int
    # 日运行配额，与总量对照着看
    daily_run_quota: int


class UsageBucketRead(BaseModel):
    """时间桶或维度分解上的一格。"""

    key: str
    runs: int
    succeeded: int
    failed: int
    running: int
    tool_calls: int
    prompt_chars: int
    answer_chars: int
    errors: int
    avg_duration_ms: int
    # token 口径：模型上报才计入
    prompt_tokens: int = 0
    completion_tokens: int = 0
    # 上报了 token 的运行数与占比——token 合计的覆盖范围
    runs_with_usage: int = 0
    usage_coverage: float = 0.0
    # 金额口径：token 已上报且价格表命中的运行才计入（微单位，1e-6 币种单位）
    cost_micros: int = 0
    runs_with_cost: int = 0
    cost_coverage: float = 0.0
    currency: str = "USD"


class UsageBreakdownRead(UsageBucketRead):
    """维度分解项：key 是原始标识，label 是给人看的名字。"""

    label: str


class PlatformUsageRead(BaseModel):
    """平台超管看到的跨租户用量与金额。"""

    days: int
    currency: str
    tenants: list[UsageBreakdownRead]
    total: UsageOverviewRead


# ----------------------------------------------------------------------
# AI 网关
# ----------------------------------------------------------------------


class GatewayFallbackRead(BaseModel):
    """候选链上的一级备选。"""

    provider: str
    model: str = ""


class GatewayProviderRead(BaseModel):
    """一个上游的对外形态。

    **密钥只给打码后的值**：网关能读配置不等于能把凭据端出去。
    """

    id: str
    kind: str
    base_url: str = ""
    api_key: str | None = None
    timeout_seconds: float = 0.0
    default_model: str = ""
    # True 表示这是「用旧配置合成」的上游（没有独立的 MODEL_PROVIDERS 条目）
    legacy: bool = False


class GatewayRouteRead(BaseModel):
    """一条路由规则。"""

    match: str
    provider: str
    model: str = ""
    fallbacks: list[GatewayFallbackRead] = Field(default_factory=list)


class GatewayMatchedRead(BaseModel):
    """某个逻辑模型实际会打到哪。"""

    model: str
    provider: str
    upstream_model: str
    fallbacks: list[GatewayFallbackRead] = Field(default_factory=list)


class GatewayProvidersRead(BaseModel):
    """网关的只读视图：上游清单 + 路由规则 + 熔断状态。"""

    providers: list[GatewayProviderRead]
    routes: list[GatewayRouteRead]
    # 熔断状态：key 是 "上游:模型"，value 是 {state, samples, error_rate}
    circuits: dict[str, dict[str, Any]] = Field(default_factory=dict)
    # 指定 model 时给出的命中结果
    matched: GatewayMatchedRead | None = None


class QuotaStatusRead(BaseModel):
    """当前窗口的配额状态。"""

    scope_type: str
    scope_id: str
    window_kind: str
    limit_tokens: int
    limit_runs: int | None = None
    consumed_tokens: int = 0
    reserved_tokens: int = 0
    used_tokens: int = 0
    consumed_runs: int = 0
    source: str = "db"
    window_start: str = ""
    # 窗口什么时候重置——超限时前端要显示这个
    resets_at: str = ""


class QuotaLimitRead(BaseModel):
    """一条配额上限配置。"""

    id: str
    scope_type: str
    scope_id: str
    window_kind: str
    limit_tokens: int
    limit_runs: int | None = None
    created_at: UtcDatetime


class QuotaLimitCreate(BaseModel):
    """创建 / 覆盖一条配额上限。

    同一 (scope_type, scope_id, window_kind) 只能有一条——重复提交是覆盖，
    不是叠加两条限额。
    """

    scope_type: Literal["key", "user", "agent", "tenant", "global"]
    scope_id: str = ""
    window_kind: Literal["hour", "day", "month"] = "day"
    limit_tokens: int = Field(ge=0)
    limit_runs: int | None = Field(default=None, ge=0)


# ---------------------------------------------------------------- ABAC


class AbacRuleRead(BaseModel):
    """一条资源级授权规则。"""

    id: str
    name: str
    description: str | None
    effect: str
    resource_type: str
    action: str
    subject_roles: list[str]
    subject_user_ids: list[str]
    match: dict[str, Any]
    priority: int
    enabled: bool
    created_at: UtcDatetime


class AbacRuleCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=1000)
    effect: Literal["allow", "deny"] = "allow"
    resource_type: Literal["agent", "knowledge_base", "artifact", "conversation", "*"]
    action: Literal["read", "write", "*"] = "*"
    subject_roles: list[str] = Field(default_factory=list, max_length=10)
    subject_user_ids: list[str] = Field(default_factory=list, max_length=100)
    match: dict[str, Any] = Field(default_factory=dict)
    priority: int = 100
    enabled: bool = True


class AbacRuleUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=1000)
    effect: Literal["allow", "deny"] | None = None
    resource_type: Literal["agent", "knowledge_base", "artifact", "conversation", "*"] | None = None
    action: Literal["read", "write", "*"] | None = None
    subject_roles: list[str] | None = Field(default=None, max_length=10)
    subject_user_ids: list[str] | None = Field(default=None, max_length=100)
    match: dict[str, Any] | None = None
    priority: int | None = None
    enabled: bool | None = None


class AbacCheckRequest(BaseModel):
    action: Literal["read", "write"]
    resource_type: Literal["agent", "knowledge_base", "artifact", "conversation"]
    resource_id: str


class AbacCheckResult(BaseModel):
    allowed: bool
    reason: str
    enforced: bool
    rule: str | None = None


# ------------------------------------------------- 按工具调用次数配额


class ToolQuotaLimitRead(BaseModel):
    id: str
    scope_type: str
    scope_id: str
    tool_name: str
    window_kind: str
    limit_calls: int
    enabled: bool
    created_at: UtcDatetime


class ToolQuotaLimitCreate(BaseModel):
    scope_type: Literal["key", "user", "agent", "tenant", "global"]
    scope_id: str = ""
    # "*" 表示该作用域下所有工具；也可以指定一个具体工具名
    tool_name: str = Field(default="*", min_length=1, max_length=120)
    window_kind: Literal["hour", "day", "month"] = "day"
    limit_calls: int = Field(ge=0)
    enabled: bool = True


class ToolQuotaStatusRead(BaseModel):
    tool_name: str
    scope_type: str
    scope_id: str
    window_kind: str
    limit_calls: int
    consumed_calls: int
    resets_at: str
    source: str


# ---------------------------------------------------------------- 偏好设置


class PreferenceUpdate(BaseModel):
    """写偏好：整体合并，值为 null 的键表示删除该偏好。"""

    preferences: dict[str, Any] = Field(default_factory=dict)


class PreferenceRead(BaseModel):
    """读偏好：只返回当前身份自己的偏好。"""

    preferences: dict[str, Any] = Field(default_factory=dict)


# ------------------------------------------------------------ 管理员后台


class AdminTenantRead(BaseModel):
    id: str
    name: str
    status: str
    created_at: UtcDatetime
    updated_at: UtcDatetime
    member_count: int = 0
    api_key_count: int = 0


class AdminMemberRead(BaseModel):
    id: str
    tenant_id: str
    subject: str
    role: str
    created_at: UtcDatetime


class AdminApiKeyRead(BaseModel):
    id: str
    name: str
    tenant_id: str
    role: str
    enabled: bool
    is_platform_admin: bool
    key_prefix: str
    # 这把密钥绑到了谁
    user_id: str | None = None
    user_subject: str | None = None
    user_display_name: str | None = None
    created_at: UtcDatetime
    last_used_at: UtcDatetime | None = None


# ---------------------------------------------------------------- 用户（人）


class UserCreate(BaseModel):
    """管理员手工建一个人（`local:` 来源）。"""

    display_name: str = Field(min_length=1, max_length=120)
    # 不给就自动生成 `local:<随机>`；给了就按它归一化（同租户内唯一）
    subject: str | None = Field(default=None, max_length=200)
    # 可选：同时设置用户名密码登录的初始密码
    password: str | None = Field(default=None, min_length=8, max_length=200)
    # 邮箱：邀请流程靠它认领身份（被邀人接受邀请时按邮箱对上号，
    # 见 services/identity/membership_invitations.py）。没有邮箱的人没法被邀请流程匹配到。
    email: str | None = Field(default=None, max_length=320)


class UserRead(BaseModel):
    """租户内的一个「人」。"""

    model_config = ConfigDict(from_attributes=True)
    id: str
    tenant_id: str
    subject: str
    display_name: str
    # oidc / api_key / local
    auth_source: str
    # 邮箱：邀请流程按它认领身份（见 services/identity/membership_invitations.py）
    email: str | None = None
    created_at: UtcDatetime
    updated_at: UtcDatetime


class PasswordLogin(BaseModel):
    username: str = Field(min_length=1, max_length=200)
    password: str = Field(min_length=1, max_length=200)


class PasswordLoginResult(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_at: UtcDatetime


class PasswordSet(BaseModel):
    password: str = Field(min_length=8, max_length=200)


class AdminUserRead(UserRead):
    """平台超管视角：租户里的人 + 他名下的密钥。"""

    api_keys: list[AdminApiKeyRead] = Field(default_factory=list)


class AdminApiKeyRebind(BaseModel):
    """把密钥改绑到某个已存在的人。"""

    user_id: str = Field(min_length=1, max_length=36)


class AdminOverview(BaseModel):
    """平台级概览计数。"""

    tenants: int = 0
    active_tenants: int = 0
    api_keys: int = 0
    memberships: int = 0
    tool_definitions: int = 0
    runs: int = 0
    artifacts: int = 0
    audit_logs: int = 0


# ---------------------------------------------------------------- MCP 服务器


class McpServerRead(BaseModel):
    name: str
    description: str = ""
    command: str
    args: list[str] = Field(default_factory=list)
    # 只列环境变量**名**，不列值：值属于凭据，不该随列表接口出去。
    env_keys: list[str] = Field(default_factory=list)
    timeout_seconds: float = 10.0
    # env（运维用环境变量声明）/ installed（平台超管从市场装进来）
    source: str = "env"
    # streamable-http 的地址。非平台超管拿到空串——地址里可能带 token。
    url: str = ""
    # stdio（本地子进程）/ http（streamable-http）
    transport: str = "stdio"
    # 只列请求头**名**，不列值：值属于凭据。
    header_keys: list[str] = Field(default_factory=list)


class McpServerListRead(BaseModel):
    servers: list[McpServerRead] = Field(default_factory=list)


class McpMarketEntryRead(BaseModel):
    name: str
    description: str = ""
    command: str
    args: list[str] = Field(default_factory=list)
    env_keys: list[str] = Field(default_factory=list)
    timeout_seconds: float = 10.0
    installed: bool = False
    # streamable-http 的地址。非平台超管拿到空串。
    url: str = ""
    # stdio（本地子进程）/ http（streamable-http）
    transport: str = "stdio"
    # 只列请求头**名**，不列值。
    header_keys: list[str] = Field(default_factory=list)


class McpMarketRead(BaseModel):
    entries: list[McpMarketEntryRead] = Field(default_factory=list)


# ------------------------------------------------------------ 语义缓存 / Prompt 防火墙


class SemanticCacheStatsRead(BaseModel):
    entries: int = 0
    hits: int = 0


# 内容审核的作用面：input/output 是对话两侧，其余三个是数据面（FR-5）。
GuardrailDirection = Literal[
    "input",
    "output",
    "tool_result",
    "tool_args",
    "knowledge",
    "attachment",
    "memory",
    "summary",
    "mem_write",
]
GuardrailPolicyKind = Literal["regex", "model", "grounding"]
GuardrailFailurePolicy = Literal["", "fail_open", "fail_closed"]


class GuardrailPolicyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    direction: GuardrailDirection = "input"
    action: Literal["block", "redact", "log"] = "block"
    kind: GuardrailPolicyKind = "regex"
    rules: list[dict[str, Any]] = Field(default_factory=list, max_length=50)
    config: dict[str, Any] = Field(default_factory=dict)
    model: str = Field(default="", max_length=120)
    timeout_seconds: float | None = Field(default=None, ge=0.1, le=120)
    failure_policy: GuardrailFailurePolicy = ""
    enabled: bool = True

    @model_validator(mode="after")
    def validate_kind(self) -> "GuardrailPolicyCreate":
        if self.kind == "regex" and not self.rules:
            raise ValueError("正则 rail 必须提供至少一条规则")
        if self.kind == "model" and self.action not in ("block", "log"):
            raise ValueError("模型 rail 只支持 block / log 动作")
        if self.kind == "grounding":
            if self.direction != "output":
                raise ValueError("grounding rail 只支持 output")
            if self.action not in ("block", "log"):
                raise ValueError("grounding rail 只支持 block / log 动作")
        return self


class GuardrailPolicyUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    direction: GuardrailDirection | None = None
    action: Literal["block", "redact", "log"] | None = None
    rules: list[dict[str, Any]] | None = Field(default=None, max_length=50)
    config: dict[str, Any] | None = None
    model: str | None = Field(default=None, max_length=120)
    timeout_seconds: float | None = Field(default=None, ge=0.1, le=120)
    failure_policy: GuardrailFailurePolicy | None = None
    enabled: bool | None = None

    @model_validator(mode="after")
    def reject_explicit_nulls(self) -> "GuardrailPolicyUpdate":
        for field in (
            "name",
            "direction",
            "action",
            "rules",
            "config",
            "model",
            "failure_policy",
            "enabled",
        ):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} 不可为 null")
        return self


class GuardrailPolicyRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    direction: str
    action: str
    kind: str = "regex"
    rules: list[dict[str, Any]]
    config: dict[str, Any] = Field(default_factory=dict)
    model: str = ""
    timeout_seconds: float | None = None
    failure_policy: str = ""
    enabled: bool
    created_at: UtcDatetime
    updated_at: UtcDatetime


class GuardrailEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    policy_id: str | None
    direction: str
    action: str
    rule: str
    content_sha256: str
    content_chars: int
    run_id: str | None
    created_at: UtcDatetime


class GuardrailPolicyImport(BaseModel):
    """声明式策略导入文档；``replace`` 为 true 时删除文档里没有的既有策略。"""

    format_version: Literal[1] = 1
    replace: bool = False
    policies: list[dict[str, Any]] = Field(min_length=1, max_length=200)


class GuardrailPolicySnapshotCreate(BaseModel):
    note: str = Field(default="", max_length=200)


class GuardrailPolicySnapshotRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    version: int
    note: str
    policy_count: int
    created_by: str
    created_at: UtcDatetime


class GuardrailPolicySnapshotDetail(GuardrailPolicySnapshotRead):
    payload: list[dict[str, Any]]


class GuardrailPolicyTemplateCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=500)
    policies: list[dict[str, Any]] = Field(min_length=1, max_length=50)
    enabled: bool = True


class GuardrailPolicyTemplateUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=500)
    policies: list[dict[str, Any]] | None = Field(default=None, min_length=1, max_length=50)
    enabled: bool | None = None

    @model_validator(mode="after")
    def reject_explicit_nulls(self) -> "GuardrailPolicyTemplateUpdate":
        for field in ("name", "description", "policies", "enabled"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} 不可为 null")
        return self


class GuardrailPolicyTemplateRead(BaseModel):
    id: str
    name: str
    description: str
    version: int
    enabled: bool
    effective_enabled: bool
    is_builtin: bool
    policy_count: int
    policies: list[dict[str, Any]]
    overridden: bool
    override_enabled: bool
    created_by: str
    created_at: UtcDatetime
    updated_at: UtcDatetime


class GuardrailPolicyTemplateVersionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    template_id: str
    version: int
    name: str
    description: str
    policies: list[dict[str, Any]]
    created_by: str
    created_at: UtcDatetime


class GuardrailPolicyTemplateOverrideUpdate(BaseModel):
    enabled: bool = True
    policies: list[dict[str, Any]] | None = Field(default=None, max_length=50)


class GuardrailPolicyTemplateOverrideRead(BaseModel):
    template_id: str
    enabled: bool
    policies: list[dict[str, Any]] | None
    overridden: bool = True


# ---------------------------------------------------------------------------
# 数据分级（V0.5）
# ---------------------------------------------------------------------------


class SensitivityLevelRead(BaseModel):
    """一个级别的展示信息。级别本身是固定枚举，这里只给名称，不给增删。"""

    code: SensitivityLevel
    name: str
    rank: int


class EgressDestinationRead(BaseModel):
    """一条外发目的地规则：目标 + 允许接收的最严级别。"""

    target: str
    max_sensitivity: SensitivityLevel


class ConfidentialitySettingsRead(BaseModel):
    """生效中的分级配置。

    `sources` 说明每个键的生效来源（env / tenant / default）——
    「界面改了为什么不生效」几乎总是因为环境变量把值钉死了，
    把来源直接返回给前端比写一段文档更有效。
    """

    enabled: bool
    default_sensitivity: SensitivityLevel
    # 是否允许下载 L4 产物（默认否）。前端据此在下载按钮旁做提示。
    l4_download_enabled: bool = False
    sources: dict[str, str] = Field(default_factory=dict)
    levels: list[SensitivityLevelRead] = Field(default_factory=list)
    egress: list[EgressDestinationRead] = Field(default_factory=list)


class ConfidentialitySettingsUpdate(BaseModel):
    """改租户级开关、默认级别与 L4 下载开关。

    只接受显式传的字段（PATCH 语义）；三项都在运行时配置白名单内，
    写进去之后热生效，不需要重启。环境变量显式设置时，写仍会成功但不会生效——
    `ConfidentialitySettingsRead.sources` 会把这件事说清楚。
    """

    enabled: bool | None = None
    default_sensitivity: SensitivityLevel | None = None
    l4_download_enabled: bool | None = None

    @model_validator(mode="after")
    def reject_empty(self):
        if not self.model_fields_set:
            raise ValueError("至少提供一个字段")
        for name in self.model_fields_set:
            if getattr(self, name) is None:
                raise ValueError(f"{name} 不能显式设为 null")
        return self


class FlowReportLevel(BaseModel):
    """按级别聚合的外发/下载结果。"""

    level: SensitivityLevel
    allow: int = 0
    deny: int = 0


class FlowReportAction(BaseModel):
    """按动作聚合：`egress.deny` 与 `artifact.download` 各自一行。"""

    action: str
    allow: int = 0
    deny: int = 0


class FlowReportDestination(BaseModel):
    """按目的地聚合。`target` 为 None 表示该目的地已从白名单移除。"""

    target: str | None = None
    allow: int = 0
    deny: int = 0


class FlowReportRead(BaseModel):
    """数据流向报表：只含聚合计数，不含任何内容。

    回答的是客户最关心的一句话：**我的哪一级数据，在什么时候，去了哪里、
    被拒了几次**。明细仍然只在 `/audit-logs` 里，且同样不含正文。
    """

    days: int
    totals: dict[str, int] = Field(default_factory=dict)
    by_level: list[FlowReportLevel] = Field(default_factory=list)
    by_action: list[FlowReportAction] = Field(default_factory=list)
    by_destination: list[FlowReportDestination] = Field(default_factory=list)


class RetentionPolicyRead(BaseModel):
    """一类数据的留存策略。`days = 0` 或 `enabled = False` 表示不清理。"""

    data_class: str
    label: str
    days: int
    enabled: bool
    updated_at: UtcDatetime | None = None


class RetentionPoliciesRead(BaseModel):
    items: list[RetentionPolicyRead] = Field(default_factory=list)


class RetentionPolicyUpdate(BaseModel):
    days: int = Field(ge=0, le=3650)
    enabled: bool = True


# ---------------------------------------------------------------------------
# 连接器（Connector）
# ---------------------------------------------------------------------------


class ConnectorCredentialFieldRead(BaseModel):
    key: str
    label: str
    field_type: str = "password"
    required: bool = True
    placeholder: str = ""


class ConnectorRead(BaseModel):
    """目录里的一条连接器元数据（不含任何凭据）。"""

    kind: str
    name: str
    description: str = ""
    category: str = "other"
    auth_kind: str
    doc_url: str = ""
    # 去哪儿拿凭证（手动粘贴 token 的连接器需要；OAuth 连接器留空）
    quick_auth_url: str = ""
    icon: str = "plug"
    credential_fields: list[ConnectorCredentialFieldRead] = Field(default_factory=list)


class ConnectorListRead(BaseModel):
    connectors: list[ConnectorRead] = Field(default_factory=list)


class ConnectorInstanceRead(BaseModel):
    """一条已建立的连接。``credentials`` 永不出现在这里。"""

    id: str
    kind: str
    name: str
    scope: str
    auth_kind: str
    status: str
    owner_user_id: str | None = None
    created_by: str = ""
    server_name: str = ""
    # 连接器级白名单；空列表 = 不限制
    allowed_tools: list[str] = Field(default_factory=list)
    allowed_agent_ids: list[str] = Field(default_factory=list)
    expires_at: UtcDatetime | None = None
    last_checked_at: UtcDatetime | None = None
    created_at: UtcDatetime


class ConnectorInstanceListRead(BaseModel):
    instances: list[ConnectorInstanceRead] = Field(default_factory=list)


class ConnectorInstanceCreate(BaseModel):
    kind: str
    name: str = ""
    # personal（默认）/ tenant；tenant 需要租户管理员
    scope: str = "personal"
    credentials: dict[str, str] = Field(default_factory=dict)
    # 远程工具名白名单；空 = 全放行
    allowed_tools: list[str] = Field(default_factory=list)
    # 只允许这些 Agent 使用；空 = 不限
    allowed_agent_ids: list[str] = Field(default_factory=list)


class ConnectorInstanceUpdate(BaseModel):
    name: str | None = None
    credentials: dict[str, str] | None = None
    allowed_tools: list[str] | None = None
    allowed_agent_ids: list[str] | None = None


class ConnectorTestRead(BaseModel):
    ok: bool
    status: str
    tool_count: int = 0
    error: str = ""


class ConnectorSyncRead(BaseModel):
    instance_id: str
    server: str
    registered: list[ToolRead] = Field(default_factory=list)
    skipped: list[str] = Field(default_factory=list)

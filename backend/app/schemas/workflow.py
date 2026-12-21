from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.common import UtcDatetime


class WorkflowAgentRunCreate(BaseModel):
    """以工作流方式跑一次 Agent：给会话 + 一条消息。"""

    conversation_id: str = Field(min_length=1, max_length=36)
    content: str = Field(min_length=1, max_length=30000)


class WorkflowExecutionRead(BaseModel):
    """工作流执行状态。`step` 是已完成的步数（线性 0..3，节点图是已完成节点数）。"""

    model_config = ConfigDict(from_attributes=True)
    id: str
    kind: str
    status: str
    step: int
    # workflow_run 专用：哪份定义、当前在跑哪个节点
    workflow_id: str | None = None
    current_node: str | None = None
    output: dict[str, Any] | None = None
    error_code: str | None = None
    error_message: str | None = None
    attempts: int
    created_at: UtcDatetime
    started_at: UtcDatetime | None
    finished_at: UtcDatetime | None


class WorkflowExecutionDetailRead(WorkflowExecutionRead):
    """详情多两块：每个节点的产出、待审批信息（列表接口不带，避免 payload 过大）。"""

    node_outputs: dict[str, Any] | None = None
    approval: dict[str, Any] | None = None
    form: dict[str, Any] | None = None
    delay: dict[str, Any] | None = None
    subflow: dict[str, Any] | None = None
    input: dict[str, Any] | None = None
    node_state: dict[str, Any] | None = None
    node_policies: dict[str, Any] | None = None
    interactions: list[dict[str, Any]] | None = None


class WorkflowDefinitionCreate(BaseModel):
    """新建工作流定义：`spec` 是 DSL（对象，或 JSON / YAML 文本）。

    允许文本是为了让 CLI 直接 `--file spec.yaml`：解析与校验都只有服务端一份实现，
    客户端不需要为一个输入格式装 YAML 库。
    """

    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    spec: dict[str, Any] | str
    enabled: bool = True


class WorkflowDefinitionUpdate(BaseModel):
    """PATCH 语义：只改发过来的字段。改 spec 会把 version +1。"""

    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    spec: dict[str, Any] | str | None = None
    enabled: bool | None = None


class WorkflowDefinitionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    description: str | None = None
    spec: dict[str, Any]
    version: int
    enabled: bool
    created_at: UtcDatetime
    updated_at: UtcDatetime


class WorkflowSpecValidateRequest(BaseModel):
    """只校验不落库：编辑器边写边看哪里错。`spec` 可以是对象或 JSON / YAML 文本。"""

    spec: dict[str, Any] | str


class WorkflowSpecValidateRead(BaseModel):
    valid: bool
    node_count: int = 0
    edge_count: int = 0
    mermaid: str | None = None


class WorkflowRunCreate(BaseModel):
    """按定义跑一次。`input` 就是 DSL 里的 `{{input.*}}`。"""

    input: dict[str, Any] = Field(default_factory=dict)


class WorkflowApprovalCreate(BaseModel):
    approved: bool
    reason: str | None = Field(default=None, max_length=500)
    token: str | None = Field(default=None, max_length=120)


class WorkflowFormCreate(BaseModel):
    values: dict[str, Any]
    token: str | None = Field(default=None, max_length=120)


class WorkflowCancellationCreate(BaseModel):
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=200)
    reason: str | None = Field(default=None, max_length=1000)
    timeout_seconds: float | None = Field(default=None, ge=1, le=3600)


class WorkflowCancellationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    execution_id: str
    node_id: str
    idempotency_key: str
    status: str
    attempts: int
    external_job_id: str | None = None
    reason: str | None = None
    last_error: str | None = None
    requested_at: UtcDatetime
    deadline_at: UtcDatetime
    finished_at: UtcDatetime | None = None


class WorkflowOutboxEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    execution_id: str
    node_id: str | None = None
    event_type: str
    payload: dict[str, Any]
    status: str
    attempts: int
    available_at: UtcDatetime
    created_at: UtcDatetime
    published_at: UtcDatetime | None = None
    dead_lettered_at: UtcDatetime | None = None
    last_error: str | None = None


class WorkflowDiagramRead(BaseModel):
    mermaid: str

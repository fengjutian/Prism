from datetime import datetime
from uuid import uuid4

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import TenantScoped, now_utc


class Workflow(TenantScoped):
    """工作流定义（V1.0）：一份可校验、可版本化的节点图。

    与 `WorkflowExecution` 的分工：这张表存**声明**（做什么），
    `workflow_executions.payload.spec` 存**快照**（这次跑的到底是哪一版）。
    改了定义不会影响在跑的实例——这是排查「昨天还好好的」的前提。
    """

    __tablename__ = "workflows"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    name: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    # DSL 原文：nodes / edges / output。校验失败的定义不允许落库。
    spec: Mapped[dict] = mapped_column(JSON, default=dict)
    # 每次更新 +1。执行记录靠这个字段指认「跑的是第几版」。
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)


class WorkflowExecution(TenantScoped):
    """一次持久化工作流执行（V0.4）。

    目的只有一个：让「运行一次 Agent」不再绑在 HTTP 进程上。进程崩了，
    执行记录还停在某个 step 上，可以直接续跑。

    **不记录模型消息**：真正的会话/消息仍在 `messages` 表里，这里只记
    「走到哪一步、输入是什么、输出是什么」。工作流是编排层，不是数据层。

    两种 `kind` 共用这张表：

    - `agent_run`：线性三步（prepare / respond / finish），见 `workflows/execution.py`；
    - `workflow_run`：节点图，进度在 `current_node` + `node_outputs`，
      见 `workflows/graph.py`。
    """

    __tablename__ = "workflow_executions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    # agent_run（线性）/ workflow_run（节点图）
    kind: Mapped[str] = mapped_column(String(40), nullable=False, default="agent_run")
    # pending | running | waiting_approval | succeeded | failed
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending", index=True)
    # 已完成的步数：线性流程是 0..len(STEPS)，节点图是已完成（含跳过）的节点数
    step: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # workflow_run 专用：定义 id、正在执行的节点、每个节点的产出。
    workflow_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    current_node: Mapped[str | None] = mapped_column(String(80), nullable=True)
    node_outputs: Mapped[dict] = mapped_column(JSON, default=dict)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    output: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(40), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class WorkflowNodeClaim(TenantScoped):
    """A cross-process lease for one workflow node."""

    __tablename__ = "workflow_node_claims"

    execution_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("workflow_executions.id", ondelete="CASCADE"), primary_key=True
    )
    node_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    owner: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    fence: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    cancel_requested: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="0")
    lease_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    heartbeat_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now_utc)


class WorkflowNodeResult(TenantScoped):
    """Durable idempotency record written before a node result is merged into its execution."""

    __tablename__ = "workflow_node_results"
    __table_args__ = (
        Index("uq_workflow_node_results_idempotency_key", "idempotency_key", unique=True),
    )

    execution_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("workflow_executions.id", ondelete="CASCADE"), primary_key=True
    )
    node_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(200), nullable=True)
    fence: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="succeeded")
    port: Mapped[str] = mapped_column(String(40), nullable=False, default="out")
    output: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc, onupdate=now_utc
    )


class WorkflowOutboxEvent(TenantScoped):
    """Transactional workflow event awaiting publication by the maintenance worker."""

    __tablename__ = "workflow_outbox_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    execution_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("workflow_executions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    node_id: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    event_type: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending", index=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now_utc)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now_utc)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    dead_lettered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)


class WorkflowCancellationRequest(TenantScoped):
    """Durable, idempotent cancellation request for a running or waiting node."""

    __tablename__ = "workflow_cancellation_requests"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "idempotency_key",
            name="uq_workflow_cancellation_tenant_idempotency",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    execution_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("workflow_executions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    node_id: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    idempotency_key: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="cancel_requested", index=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    external_job_id: Mapped[str | None] = mapped_column(String(160), nullable=True, index=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now_utc)
    deadline_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

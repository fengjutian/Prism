from datetime import datetime
from uuid import uuid4

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import TenantScoped, now_utc


class Memory(TenantScoped):
    """长期记忆：跨会话保留的事实、偏好与约定。

    agent_id 为空表示租户级记忆（所有 Agent 可见）；否则只对该 Agent 生效。
    """

    __tablename__ = "memories"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    agent_id: Mapped[str | None] = mapped_column(
        ForeignKey("agents.id", ondelete="CASCADE"), nullable=True, index=True
    )
    content: Mapped[str] = mapped_column(Text, nullable=False)
    tags: Mapped[list] = mapped_column(JSON, default=list)
    # 记忆级别（V0.5）：从来源会话提炼时继承会话级别，人工新增按默认级别。
    sensitivity: Mapped[str] = mapped_column(String(2), nullable=False, default="L1", server_default="L1")
    source_conversation_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)


class MemoryAnnotation(TenantScoped):
    """记忆的宿主标注：事实本身在 prism_memory 的 AtomCard 里。

    只放本产品才关心的字段（密级 / 标签 / 来源会话 / 归属 Agent）。
    主键就是 AtomCard.id，所以「一条记忆」在两个库里是同一个 id。
    """

    __tablename__ = "memory_annotations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    agent_id: Mapped[str | None] = mapped_column(
        ForeignKey("agents.id", ondelete="CASCADE"), nullable=True, index=True
    )
    tags: Mapped[list] = mapped_column(JSON, default=list)
    sensitivity: Mapped[str] = mapped_column(String(2), nullable=False, default="L1", server_default="L1")
    source_conversation_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, index=True)


class MemoryToken(TenantScoped):
    """给终端（Claude Code / Cursor / DSH）接入 MCP 用的窄凭据。

    只对 ``/api/v1/mcp/memory`` 生效，权限按 ``read_only`` 收窄；
    与 API Key 不同，它不代表某个人，只代表「某个终端」。
    """

    __tablename__ = "memory_tokens"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    label: Mapped[str] = mapped_column(String(120), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    token_prefix: Mapped[str] = mapped_column(String(16), nullable=False)
    read_only: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="1")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

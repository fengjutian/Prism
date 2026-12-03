"""会话历史版本化的请求 / 响应模型。"""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.schemas.dto import ConversationRead, UtcDatetime


class ConversationVersionRead(BaseModel):
    """列表项：不带快照正文，避免一页几十版把响应撑大。"""

    id: str
    conversation_id: str
    version: int
    message_count: int
    source: str
    label: str | None = None
    run_id: str | None = None
    created_by: str | None = None
    created_at: UtcDatetime


class ConversationVersionList(BaseModel):
    items: list[ConversationVersionRead]


class ConversationVersionDetail(ConversationVersionRead):
    snapshot: list[dict] = Field(default_factory=list)
    summary: str | None = None
    summary_message_count: int = 0


class ConversationVersionCreate(BaseModel):
    label: str | None = Field(default=None, max_length=120)


class ConversationVersionRestoreResult(BaseModel):
    # 新会话的完整形状：前端拿它直接切过去，不必再查一次列表。
    conversation: ConversationRead
    message_count: int
    version: int
    restored_from: str


def version_read(row) -> ConversationVersionRead:
    return ConversationVersionRead(
        id=row.id,
        conversation_id=row.conversation_id,
        version=row.version,
        message_count=row.message_count,
        source=row.source,
        label=row.label,
        run_id=row.run_id,
        created_by=row.created_by,
        created_at=row.created_at,
    )

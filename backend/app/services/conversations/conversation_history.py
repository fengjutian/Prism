"""会话历史版本化：快照、回溯、按快照恢复。

三个刻意的取舍：

1. **快照是全量 JSON**，不是增量链。回溯不必重放，代价是占空间；
   空间靠「只保留最近 N 版」控制（`CONVERSATION_VERSION_RETENTION`，<=0 关闭）。
2. **恢复不覆写原消息表**。历史即真相：覆写会破坏消息的不可变性，也让审计
   无法回答「当时到底有哪些消息」。恢复 = 拿快照复制出一个**新会话**。
3. **摘要状态与消息列表同版本存**。只存消息不存 `summary_message_count`，
   恢复出来的会话会出现「摘要覆盖了不存在的消息」。
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.models.entities import Conversation, ConversationVersion, Message, now_utc

# 与 conversation_fork 保持一致：一次快照/恢复最多处理这么多条。
MAX_VERSION_MESSAGES = 5000

SOURCE_AUTO = "auto"
SOURCE_MANUAL = "manual"
SOURCE_FORK = "fork"


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def list_messages(db: Session, conversation_id: str) -> list[Message]:
    """按 `(created_at, id)` 取消息。

    排序必须带 `id`：Mock provider 下两条消息可能落在同一微秒，
    只按时间排序结果不稳定。
    """
    return list(
        db.scalars(
            select(Message)
            .where(Message.conversation_id == conversation_id)
            .order_by(Message.created_at, Message.id)
        ).all()
    )


def snapshot_messages(
    db: Session, conversation_id: str, *, rows: list[Message] | None = None
) -> list[dict]:
    """把当前消息序列化成可落库的 JSON 列表。

    `rows` 允许调用方传入已经取好的消息行（分叉路径本来就要查一次），
    省掉一次重复查询；不传就自己按 `(created_at, id)` 取。
    """
    items = list_messages(db, conversation_id) if rows is None else list(rows)
    if len(items) > MAX_VERSION_MESSAGES:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"会话消息过多（{len(items)} 条），超过快照上限 {MAX_VERSION_MESSAGES}",
            status_code=422,
        )
    return [
        {
            "role": row.role,
            "content": row.content,
            **({"citations": row.citations} if row.citations else {}),
            "created_at": _as_utc(row.created_at).isoformat() if row.created_at else None,
        }
        for row in items
    ]


def write_messages(db: Session, conversation_id: str, messages: list[dict]) -> int:
    """把快照里的消息复制进一个会话，返回写入条数。"""
    for item in messages:
        raw = item.get("created_at")
        try:
            created_at = datetime.fromisoformat(raw) if raw else now_utc()
        except (TypeError, ValueError):
            created_at = now_utc()
        role = item.get("role")
        db.add(
            Message(
                conversation_id=conversation_id,
                # role 原样复制（含空串）：分叉路径要求复制结果逐字节不变。
                role="user" if role is None else str(role),
                content=str(item.get("content") or ""),
                citations=item.get("citations") or [],
                created_at=created_at,
            )
        )
    db.flush()
    return len(messages)


def _next_version(db: Session, conversation_id: str) -> int:
    current = db.scalar(
        select(func.max(ConversationVersion.version)).where(
            ConversationVersion.conversation_id == conversation_id
        )
    )
    return int(current or 0) + 1


def _prune(db: Session, conversation_id: str, retention: int) -> None:
    """只保留最近 retention 版；retention <= 0 表示不清理。"""
    if retention <= 0:
        return
    latest = db.scalar(
        select(func.max(ConversationVersion.version)).where(
            ConversationVersion.conversation_id == conversation_id
        )
    )
    if latest is None:
        return
    cutoff = int(latest) - retention
    if cutoff <= 0:
        return
    db.execute(
        delete(ConversationVersion).where(
            ConversationVersion.conversation_id == conversation_id,
            ConversationVersion.version <= cutoff,
        )
    )


def create_version(
    db: Session,
    conversation: Conversation,
    *,
    source: str = SOURCE_MANUAL,
    label: str | None = None,
    run_id: str | None = None,
    created_by: str | None = None,
    snapshot: list[dict] | None = None,
    retention: int | None = None,
) -> ConversationVersion | None:
    """给会话存一版快照。`retention <= 0` 时直接跳过（返回 None）。"""
    limit = settings.conversation_version_retention if retention is None else retention
    if limit <= 0:
        return None

    messages = snapshot if snapshot is not None else snapshot_messages(db, conversation.id)
    row = ConversationVersion(
        conversation_id=conversation.id,
        version=_next_version(db, conversation.id),
        snapshot=messages,
        message_count=len(messages),
        summary=conversation.summary,
        summary_message_count=conversation.summary_message_count or 0,
        source=source,
        label=label,
        run_id=run_id,
        created_by=created_by,
    )
    db.add(row)
    db.flush()
    _prune(db, conversation.id, limit)
    db.flush()
    return row


def auto_version(
    db: Session,
    conversation: Conversation | None,
    *,
    run_id: str | None = None,
    created_by: str | None = None,
) -> ConversationVersion | None:
    """一轮对话落库后自动存版；失败不应影响主流程，调用方负责兜异常。"""
    if conversation is None:
        return None
    return create_version(
        db,
        conversation,
        source=SOURCE_AUTO,
        run_id=run_id,
        created_by=created_by,
    )


def list_versions(db: Session, conversation_id: str, *, limit: int = 50) -> list[ConversationVersion]:
    return list(
        db.scalars(
            select(ConversationVersion)
            .where(ConversationVersion.conversation_id == conversation_id)
            .order_by(ConversationVersion.version.desc())
            .limit(max(1, min(limit, 200)))
        ).all()
    )


def get_version(db: Session, conversation_id: str, version: int) -> ConversationVersion:
    row = db.scalar(
        select(ConversationVersion).where(
            ConversationVersion.conversation_id == conversation_id,
            ConversationVersion.version == version,
        )
    )
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND, "会话版本不存在", status_code=404)
    return row


def restore_version(
    db: Session,
    conversation: Conversation,
    row: ConversationVersion,
    *,
    title: str | None = None,
) -> tuple[Conversation, int]:
    """按快照新建一个会话；原会话一个字段都不改。"""
    restored = Conversation(
        agent_id=conversation.agent_id,
        title=(title or f"{conversation.title} (恢复 v{row.version})")[:200],
        mode=conversation.mode,
        # 版本快照只存消息；模型与知识库是会话级设置，跟随当前会话带走
        model=conversation.model,
        knowledge_base_ids=list(conversation.knowledge_base_ids or []),
        knowledge_filters=dict(conversation.knowledge_filters or {}),
        summary=row.summary,
        summary_message_count=row.summary_message_count or 0,
        updated_at=now_utc(),
    )
    db.add(restored)
    db.flush()
    count = write_messages(db, restored.id, list(row.snapshot or []))
    return restored, count

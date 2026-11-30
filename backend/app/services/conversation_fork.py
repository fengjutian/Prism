"""会话分叉：在某个消息处把会话复制成新分支。

用途：同一段对话想试两条不同走法（换提示、换模型、换措辞），不必把原会话改坏。

两个刻意的取舍：

1. **切点按顺序位置确定，不按时间比较**。Mock provider 下两条消息可能落在同一微秒，
   用 `created_at <= target` 会多带一条；这里先按顺序取出、定位下标、再切片。
2. **部分分叉丢弃摘要**。摘要覆盖的是"前 N 条"，如果切点在覆盖范围中间，
   沿用旧摘要会让新分支的上下文凭空多出它没有的对话。所以只有**整段分叉**才复制摘要。
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.models.entities import Conversation, Message, now_utc

MAX_FORK_MESSAGES = 5000


def fork_conversation(
    db: Session,
    conversation: Conversation,
    *,
    up_to_message_id: str | None = None,
    title: str | None = None,
) -> tuple[Conversation, int]:
    """复制会话，返回 (新会话, 复制的消息条数)。"""
    messages = db.scalars(
        select(Message)
        .where(Message.conversation_id == conversation.id)
        .order_by(Message.created_at, Message.id)
    ).all()

    if len(messages) > MAX_FORK_MESSAGES:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"会话消息过多（{len(messages)} 条），超过分叉上限 {MAX_FORK_MESSAGES}",
            status_code=422,
        )

    cut = len(messages)
    if up_to_message_id:
        index = next(
            (position for position, item in enumerate(messages) if item.id == up_to_message_id),
            None,
        )
        if index is None:
            raise AppError(
                ErrorCode.NOT_FOUND,
                "指定的消息不属于该会话",
                status_code=404,
            )
        cut = index + 1

    full_fork = cut == len(messages)
    fork = Conversation(
        agent_id=conversation.agent_id,
        title=(title or f"{conversation.title} (分支)")[:200],
        mode=conversation.mode,
        # 只有整段分叉才继承摘要，理由见模块注释
        summary=conversation.summary if full_fork else None,
        summary_message_count=(conversation.summary_message_count or 0) if full_fork else 0,
        updated_at=now_utc(),
    )
    db.add(fork)
    db.flush()

    for item in messages[:cut]:
        db.add(
            Message(
                conversation_id=fork.id,
                role=item.role,
                content=item.content,
                created_at=item.created_at,
            )
        )

    db.flush()
    return fork, cut

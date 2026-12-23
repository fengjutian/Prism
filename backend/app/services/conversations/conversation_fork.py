"""会话分叉：在某个消息处把会话复制成新分支。

用途：同一段对话想试两条不同走法（换提示、换模型、换措辞），不必把原会话改坏。

两个刻意的取舍：

1. **切点按顺序位置确定，不按时间比较**。Mock provider 下两条消息可能落在同一微秒，
   用 `created_at <= target` 会多带一条；这里先按顺序取出、定位下标、再切片。
2. **部分分叉丢弃摘要**。摘要覆盖的是"前 N 条"，如果切点在覆盖范围中间，
   沿用旧摘要会让新分支的上下文凭空多出它没有的对话。所以只有**整段分叉**才复制摘要。

消息的「取」与「写」都走 `conversation_history` 的公共函数（快照 / 复制），
分叉与「按快照恢复」因此共用同一条复制路径。
"""

from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.models.entities import Conversation, now_utc
from app.services.conversations import conversation_history

MAX_FORK_MESSAGES = 5000


def _branch_parts(source: str) -> tuple[int, str]:
    number = 0
    while source.endswith(" (分支)"):
        source = source.removesuffix(" (分支)")
        number += 1
    while marker := re.match(r"【分支(?:×?([1-9][0-9]*))?】", source):
        number += int(marker[1] or 1)
        source = source[marker.end() :]
    return number, source


def _branch_title(db: Session, conversation: Conversation) -> str:
    number, base = _branch_parts(conversation.title)
    existing = db.scalars(
        select(Conversation.title).where(
            Conversation.tenant_id == conversation.tenant_id,
            Conversation.team_id == conversation.team_id,
            Conversation.agent_id == conversation.agent_id,
            Conversation.title.startswith("【分支") | Conversation.title.endswith(" (分支)"),
        )
    )
    for title in existing:
        index, name = _branch_parts(title)
        if name == base or (len(title) == 200 and base.startswith(name)):
            number = max(number, index)
    return f"【分支{number + 1}】{base}"


def fork_conversation(
    db: Session,
    conversation: Conversation,
    *,
    up_to_message_id: str | None = None,
    before: bool = False,
    title: str | None = None,
) -> tuple[Conversation, int]:
    """复制会话，返回 (新会话, 复制的消息条数)。"""
    messages = conversation_history.list_messages(db, conversation.id)

    if len(messages) > MAX_FORK_MESSAGES:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"会话消息过多（{len(messages)} 条），超过分叉上限 {MAX_FORK_MESSAGES}",
            status_code=422,
        )

    if before and not up_to_message_id:
        raise AppError(ErrorCode.VALIDATION_ERROR, "请指定分支起点", status_code=422)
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
        cut = index if before else index + 1

    full_fork = cut == len(messages)
    fork = Conversation(
        agent_id=conversation.agent_id,
        title=(title or _branch_title(db, conversation))[:200],
        mode=conversation.mode,
        sensitivity=conversation.sensitivity,
        # 分叉是「同一段对话换条路走」，模型与知识库属于会话设置，应当一起带走
        model=conversation.model,
        knowledge_base_ids=list(conversation.knowledge_base_ids or []),
        knowledge_filters=dict(conversation.knowledge_filters or {}),
        # 只有整段分叉才继承摘要，理由见模块注释
        summary=conversation.summary if full_fork else None,
        summary_message_count=(conversation.summary_message_count or 0) if full_fork else 0,
        updated_at=now_utc(),
    )
    db.add(fork)
    db.flush()

    # 复制走公共路径：快照 → 写消息。与「按快照恢复」同一套复制语义。
    conversation_history.write_messages(
        db,
        fork.id,
        conversation_history.snapshot_messages(db, conversation.id, rows=messages)[:cut],
    )

    db.flush()
    return fork, cut

"""平台无关的会话层：外部用户 → 会话 → Agent。

这一层刻意不碰任何平台协议：鉴权、租户、配额、会话绑定、审计都在这里；
签名校验与事件格式在 `adapters/` 里各自实现。
"""

from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.models.entities import Agent, ChannelLink, Conversation
from app.services.agent_runtime import AgentRuntime

logger = logging.getLogger(__name__)

DEFAULT_CHANNEL = "webhook"


def _get_or_create_conversation(
    db: Session,
    *,
    agent: Agent,
    channel: str,
    external_user_id: str,
) -> Conversation:
    link = db.scalars(
        select(ChannelLink).where(
            ChannelLink.agent_id == agent.id,
            ChannelLink.channel == channel,
            ChannelLink.external_user_id == external_user_id,
        )
    ).first()

    if link is not None:
        conversation = db.get(Conversation, link.conversation_id)
        if conversation is not None:
            return conversation
        # 会话被删了：清掉失效绑定，重建一个
        db.delete(link)
        db.flush()

    conversation = Conversation(
        agent_id=agent.id,
        title=f"{channel}: {external_user_id}"[:200],
    )
    db.add(conversation)
    db.flush()
    db.add(
        ChannelLink(
            agent_id=agent.id,
            channel=channel,
            external_user_id=external_user_id,
            conversation_id=conversation.id,
        )
    )
    db.flush()
    return conversation


async def handle_inbound(
    db: Session,
    *,
    agent_id: str,
    text: str,
    external_user_id: str,
    channel: str = DEFAULT_CHANNEL,
    conversation_id: str | None = None,
) -> tuple[Conversation, str, str]:
    """处理一条入站消息，返回 (会话, run_id, 助手回复)。"""
    agent = db.get(Agent, agent_id)
    if agent is None:
        raise AppError(ErrorCode.NOT_FOUND, "Agent not found", status_code=404)

    if conversation_id:
        conversation = db.get(Conversation, conversation_id)
        if conversation is None or conversation.agent_id != agent.id:
            raise AppError(ErrorCode.NOT_FOUND, "Conversation not found", status_code=404)
    else:
        conversation = _get_or_create_conversation(
            db,
            agent=agent,
            channel=channel,
            external_user_id=external_user_id,
        )

    _, assistant_message = await AgentRuntime().respond(db, conversation, text)
    run_id = _latest_run_id(db, conversation.id)
    return conversation, run_id, assistant_message.content


def _latest_run_id(db: Session, conversation_id: str) -> str:
    from app.models.entities import Run

    run = db.scalars(
        select(Run)
        .where(Run.conversation_id == conversation_id)
        .order_by(Run.started_at.desc())
        .limit(1)
    ).first()
    return run.id if run is not None else ""


def session_channel_name(kind: str, channel_id: str) -> str:
    """`ChannelLink.channel` 的取值：按**渠道实例**隔离会话。

    同一 Agent 可能接两个钉钉组织，两边的 staffId 体系互不相干；
    只用 kind 会让同名用户共享上下文。列宽 40，所以取 id 前 16 位
    （UUID 的随机性足够，且人类可读）。
    """
    return f"{kind}:{channel_id[:16]}"[:40]

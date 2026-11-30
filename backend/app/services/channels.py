"""通用 webhook 通道：把外部系统的消息接进来，把 Agent 的回复送回去。

这是"多渠道网关"的第一步，刻意只做**平台无关的那一层**：

- 鉴权用**标准 API Key**（沿用现成的租户、权限、配额），不另造一套密钥；
- 每个"外部用户"映射到一个会话（`ChannelLink`），保证连续对话有上下文；
- 真正的平台适配（钉钉/微信/Slack 的签名、事件格式、回执）留到各自渠道里做——
  那部分没有凭据就没法验证，不做假实现。

绑定关系存在 `ChannelLink`：`(agent, channel, external_user_id) → conversation`。
用唯一约束保证并发下不会给同一个人建出两个会话。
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

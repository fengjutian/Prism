"""平台无关的会话层：外部用户 → 会话 → Agent。

这一层刻意不碰任何平台协议：鉴权、租户、配额、会话绑定、审计都在这里；
签名校验与事件格式在 `adapters/` 里各自实现。
"""

from __future__ import annotations

import logging

from prism_gateway import InboundMessage
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.models.entities import Agent, ChannelLink, Conversation
from app.services.audit.service import AuditService
from app.services.conversations import slash as slash_service
from app.services.conversations.dispatcher import conversation_dispatcher

logger = logging.getLogger(__name__)

DEFAULT_CHANNEL = "webhook"

# 通道里能用命令，但**只能用能就地执行的那部分**：
# - client 命令要操作界面（新建会话、切视图），通道里没有界面可操作；
# - write 命令（/compact）会调模型、消耗配额，通道里没有权限上下文可校验。
# 这两类都明确回一句话，而不是悄悄当成普通消息发给模型。
CLIENT_ONLY_REPLY = "命令 {command} 只能在 Web 界面使用。"
WRITE_ONLY_REPLY = "命令 {command} 会写数据并调用模型，请在 Web 界面使用。"
_UNSUPPORTED_PART_LABELS = {
    "image": "图片",
    "audio": "语音",
    "video": "视频",
    "file": "文件",
    "rich_text": "富文本",
    "location": "位置",
    "link": "链接",
}


def unsupported_reply(parts: tuple[str, ...]) -> str:
    """非文本消息的可解释降级：不跑 Agent，也不假装已读。"""
    labels = "、".join(_UNSUPPORTED_PART_LABELS.get(part, part) for part in parts) or "非文字内容"
    return f"暂时只能处理文字消息，收到的是{labels}。请用文字描述。"


def should_ignore_group(message: InboundMessage, activation: str) -> bool:
    """群聊触发策略：默认只有被 @ 才处理；私聊不受影响。"""
    if not message.subject.is_group or activation != "mention":
        return False
    return not bool(message.subject.metadata.get("mentioned", True))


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


async def _handle_slash_command(
    db: Session,
    *,
    conversation: Conversation,
    text: str,
    actor: str,
) -> str | None:
    """在通道里执行斜杠命令；不是命令就返回 None（照常走模型）。

    为什么在**会话解析之后**判定：通道会话是按 `ChannelLink` 隐式绑定的，
    服务端命令（`/status`、`/memory`）都要一个会话才有意义。

    命中的服务端命令**不跑模型**：不产生 run、不消耗 token，
    直接把命令的正文回给用户。
    """
    spec, args = slash_service.parse(text)
    if spec is None:
        return None

    if spec.action == "client":
        return CLIENT_ONLY_REPLY.format(command=spec.command)

    if spec.write:
        # 写命令要调模型、消耗配额；通道里没有 principal 可以校验 write:agents，
        # 与其放行一条暗路，不如明确拒掉。
        return WRITE_ONLY_REPLY.format(command=spec.command)

    _title, content, _data = await slash_service.execute_server_command(
        db,
        spec,
        conversation_id=conversation.id,
        args=args,
    )

    AuditService(db).record(
        action="slash.execute",
        actor=actor,
        resource=f"slash:{spec.name}",
        decision="allow",
        reason="渠道内执行斜杠命令",
        detail={
            "command": spec.name,
            "conversation_id": conversation.id,
            "channel": True,
        },
    )
    db.commit()
    return content


async def handle_inbound(
    db: Session,
    *,
    agent_id: str,
    text: str,
    external_user_id: str,
    channel: str = DEFAULT_CHANNEL,
    conversation_id: str | None = None,
    channel_id: str | None = None,
    image_urls: tuple[str, ...] = (),
) -> tuple[Conversation, str, str]:
    """处理一条入站消息，返回 (会话, run_id, 助手回复)。

    `channel_id` 是渠道实例的 id（平台回调才有）；审计里的 actor 用它，
    没有时回落到 `channel`（通用 webhook 传的是渠道名）。
    """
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

    slash_reply = await _handle_slash_command(
        db,
        conversation=conversation,
        text=text,
        actor=f"channel:{channel_id or channel}",
    )
    if slash_reply is not None:
        # 命令不进模型：没有 run，也没有 token 消耗。
        return conversation, "", slash_reply

    _, assistant_message = await conversation_dispatcher.respond(
        db, conversation, text, image_urls=image_urls
    )
    run_id = _latest_run_id(db, conversation.id)
    return conversation, run_id, assistant_message.content


def _latest_run_id(db: Session, conversation_id: str) -> str:
    from app.models.entities import Run

    run = db.scalars(
        select(Run).where(Run.conversation_id == conversation_id).order_by(Run.started_at.desc()).limit(1)
    ).first()
    return run.id if run is not None else ""


def session_channel_name(kind: str, channel_id: str) -> str:
    """`ChannelLink.channel` 的取值：按**渠道实例**隔离会话。

    同一 Agent 可能接两个钉钉组织，两边的 staffId 体系互不相干；
    只用 kind 会让同名用户共享上下文。列宽 40，所以取 id 前 16 位
    （UUID 的随机性足够，且人类可读）。
    """
    return f"{kind}:{channel_id[:16]}"[:40]

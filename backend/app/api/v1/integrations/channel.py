"""通用 webhook 通道：外部系统把消息发进来，拿回 Agent 的回复。

这是"多渠道网关"的平台无关层：鉴权、租户、配额、会话绑定都复用现成机制，
真正的平台适配（钉钉/微信/Slack 的签名与事件格式）留给各自渠道。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.api.contracts import ResponsesSpec
from app.api.deps import get_principal, principal_actor, require_permission
from app.core.security import WRITE_AGENTS, Principal
from app.db.session import get_db
from app.schemas.dto import ChannelInboundMessage, ChannelInboundResult, ErrorEnvelope
from app.services.audit.service import AuditService
from app.services.channels import handle_inbound
from app.services.governance.rate_limit import enforce_run_quota

_ERRORS: ResponsesSpec = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    404: {"model": ErrorEnvelope, "description": "Agent 或会话不存在"},
    422: {"model": ErrorEnvelope, "description": "参数非法"},
    429: {"model": ErrorEnvelope, "description": "超过每日运行配额"},
    424: {"model": ErrorEnvelope, "description": "模型未配置"},
}

router = APIRouter(prefix="/api/v1", tags=["channels"], dependencies=[Depends(get_principal)])


@router.post(
    "/channels/webhook/messages",
    response_model=ChannelInboundResult,
    status_code=status.HTTP_200_OK,
    responses=_ERRORS,
)
async def inbound_webhook_message(
    payload: ChannelInboundMessage,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    """收一条外部消息 → 跑一次 Agent → 返回回复。

    同步返回是刻意的：大多数 IM 平台需要即时回执。代价是模型慢时这个请求就慢，
    调用方应自己设超时；需要异步可改用 cron 或自行轮询运行记录。
    """
    enforce_run_quota(db, principal.key_id)

    conversation, run_id, reply = await handle_inbound(
        db,
        agent_id=payload.agent_id,
        text=payload.text,
        external_user_id=payload.external_user_id,
        channel=payload.channel,
        conversation_id=payload.conversation_id,
    )

    AuditService(db).record(
        action="channel.inbound",
        actor=principal_actor(principal),
        resource=f"conversation:{conversation.id}",
        decision="allow",
        reason="webhook 入站消息",
        detail={
            "agent_id": payload.agent_id,
            "channel": payload.channel,
            "external_user_id": payload.external_user_id,
            "run_id": run_id,
        },
    )
    db.commit()

    return ChannelInboundResult(
        conversation_id=conversation.id,
        run_id=run_id,
        reply=reply,
    )

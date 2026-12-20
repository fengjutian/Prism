"""Guided IM bot creator endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Response
from sqlalchemy.orm import Session

from app.api.contracts import ResponsesSpec
from app.api.deps import get_principal, principal_actor, require_permission
from app.api.v1.integrations.channel_admin import _read as channel_read
from app.core.security import READ, WRITE_AGENTS, Principal
from app.core.tenancy import current_tenant
from app.db.session import get_db
from app.schemas.channel_dto import (
    BotCreatorComplete,
    BotCreatorProviderRead,
    BotCreatorSessionCreate,
    BotCreatorSessionRead,
    ChannelRead,
)
from app.schemas.dto import ErrorEnvelope
from app.services.channels import bot_creators
from app.services.channels import service as channel_service

router = APIRouter(prefix="/api/v1", tags=["channels"], dependencies=[Depends(get_principal)])

_ERRORS: ResponsesSpec = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    404: {"model": ErrorEnvelope, "description": "Agent 或会话不存在"},
    422: {"model": ErrorEnvelope, "description": "参数非法或凭据不完整"},
    503: {"model": ErrorEnvelope, "description": "未配置 SECRETS_KEY"},
}


@router.get(
    "/agents/{agent_id}/bot-creators",
    response_model=list[BotCreatorProviderRead],
    summary="列出机器人创建器",
)
def list_bot_creators(
    agent_id: str,
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    channel_service.list_channels(db, agent_id)
    return bot_creators.list_providers()


@router.post(
    "/agents/{agent_id}/bot-creators/sessions",
    response_model=BotCreatorSessionRead,
    responses=_ERRORS,
    summary="开始机器人创建会话",
)
def create_bot_creator_session(
    agent_id: str,
    payload: BotCreatorSessionCreate,
    _principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    channel_service.list_channels(db, agent_id)
    return bot_creators.start_session(
        payload.platform,
        agent_id=agent_id,
        tenant_id=current_tenant(),
    )


@router.get(
    "/agents/{agent_id}/bot-creators/sessions/{session_id}",
    response_model=BotCreatorSessionRead,
    responses=_ERRORS,
    summary="读取机器人创建会话",
)
def read_bot_creator_session(
    agent_id: str,
    session_id: str,
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    channel_service.list_channels(db, agent_id)
    return bot_creators.get_session(
        session_id,
        agent_id=agent_id,
        tenant_id=current_tenant(),
    )


@router.get(
    "/agents/{agent_id}/bot-creators/sessions/{session_id}/qr",
    responses=_ERRORS,
    summary="获取机器人创建会话的扫码二维码",
)
def read_bot_creator_qr(
    agent_id: str,
    session_id: str,
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    channel_service.list_channels(db, agent_id)
    image = bot_creators.session_qr_png(
        session_id,
        agent_id=agent_id,
        tenant_id=current_tenant(),
    )
    return Response(
        content=image,
        media_type="image/png",
        headers={"Cache-Control": "no-store"},
    )


@router.post(
    "/agents/{agent_id}/bot-creators/sessions/{session_id}/complete",
    response_model=ChannelRead,
    responses=_ERRORS,
    summary="完成机器人创建并保存渠道",
)
def complete_bot_creator_session(
    agent_id: str,
    session_id: str,
    payload: BotCreatorComplete,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    channel = bot_creators.complete_channel(
        db,
        session_id,
        agent_id=agent_id,
        name=payload.name,
        enabled=payload.enabled,
        encrypt_key=payload.encrypt_key,
        verification_token=payload.verification_token,
        app_id=payload.app_id,
        app_secret=payload.app_secret,
        actor=principal_actor(principal),
    )
    return channel_read(channel)

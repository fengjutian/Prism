"""渠道管理接口（需要身份）。

公开回调在 `channel_webhook_routes.py`，这里只做配置的增删改查。
凭据只写不读：响应里只有非敏感字段与「哪些密码字段已设置」。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, status
from prism_gateway import DeliveryError, channel_classes, get_channel_class
from sqlalchemy.orm import Session

from app.api.contracts import ResponsesSpec
from app.api.deps import get_principal, principal_actor, require_permission
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_AGENTS, Principal
from app.db.session import get_db
from app.models.entities import Channel
from app.schemas.channel_dto import (
    ChannelCreate,
    ChannelEventRead,
    ChannelFieldRead,
    ChannelKindRead,
    ChannelProbeRequest,
    ChannelProbeResult,
    ChannelPushRequest,
    ChannelRead,
    ChannelUpdate,
)
from app.schemas.dto import ErrorEnvelope
from app.services.audit.service import AuditService
from app.services.channels import config as config_service
from app.services.channels import service as channel_service

_ERRORS: ResponsesSpec = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    404: {"model": ErrorEnvelope, "description": "Agent 或渠道不存在"},
    409: {"model": ErrorEnvelope, "description": "同名渠道已存在"},
    422: {"model": ErrorEnvelope, "description": "参数非法或平台配置不完整"},
    502: {"model": ErrorEnvelope, "description": "平台拒绝发送"},
    503: {"model": ErrorEnvelope, "description": "未配置 SECRETS_KEY"},
}

router = APIRouter(prefix="/api/v1", tags=["channels"], dependencies=[Depends(get_principal)])


def _read(channel: Channel) -> ChannelRead:
    channel_class = get_channel_class(channel.kind)
    config, secrets_set = config_service.redact(channel.config_json, secret_fields=channel_class.secret_fields)
    return ChannelRead(
        id=channel.id,
        agent_id=channel.agent_id,
        kind=channel.kind,
        name=channel.name,
        enabled=bool(channel.enabled),
        config=config,
        secrets_set=secrets_set,
        webhook_path=f"/api/v1/channels/{channel.id}/webhook",
        created_at=channel.created_at,
        updated_at=channel.updated_at,
    )


@router.get(
    "/channel-kinds",
    response_model=list[ChannelKindRead],
    responses=_ERRORS,
    summary="列出内置渠道类型与表单字段",
)
def list_channel_kinds(
    _principal: Principal = Depends(require_permission(READ)),
):
    """给配置界面用的静态元数据；密码字段只声明，不返回值。"""
    return [
        ChannelKindRead(
            kind=channel_class.kind,
            label=channel_class.label,
            description=channel_class.description,
            fields=[
                ChannelFieldRead(
                    name=field.name,
                    label=field.label,
                    kind=field.kind,
                    required=field.required,
                    placeholder=field.placeholder,
                    help=field.help,
                )
                for field in channel_class.config_fields
            ],
        )
        for channel_class in channel_classes()
    ]


@router.get(
    "/agents/{agent_id}/channels",
    response_model=list[ChannelRead],
    responses=_ERRORS,
    summary="列出 Agent 的渠道",
)
def list_channels(
    agent_id: str,
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    return [_read(row) for row in channel_service.list_channels(db, agent_id)]


@router.post(
    "/agents/{agent_id}/channels",
    response_model=ChannelRead,
    status_code=status.HTTP_201_CREATED,
    responses=_ERRORS,
    summary="创建渠道",
)
def create_channel(
    agent_id: str,
    payload: ChannelCreate,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    """创建时校验平台配置必填项；凭据用 `SECRETS_KEY` 加密后落库。"""
    channel = channel_service.create_channel(
        db,
        agent_id=agent_id,
        kind=payload.kind,
        name=payload.name,
        config=payload.config,
        enabled=payload.enabled,
        actor=principal_actor(principal),
    )
    return _read(channel)


@router.get(
    "/agents/{agent_id}/channels/{channel_id}",
    response_model=ChannelRead,
    responses=_ERRORS,
    summary="读取渠道",
)
def get_channel(
    agent_id: str,
    channel_id: str,
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    return _read(channel_service.get_channel(db, agent_id, channel_id))


@router.get(
    "/agents/{agent_id}/channels/{channel_id}/events",
    response_model=list[ChannelEventRead],
    responses=_ERRORS,
    summary="列出渠道最近的回调记录",
)
def list_channel_events(
    agent_id: str,
    channel_id: str,
    limit: int = 50,
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """排障用：确认平台是否打进、去重后是否处理、回复是否投递成功。"""
    return channel_service.list_events(db, agent_id, channel_id, limit=limit)


@router.post(
    "/agents/{agent_id}/channels/probe",
    response_model=ChannelProbeResult,
    responses=_ERRORS,
    summary="保存前检查渠道配置",
)
async def probe_channel_config(
    agent_id: str,
    payload: ChannelProbeRequest,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    """用草稿配置换一次平台 access_token；空白密码字段复用 `channel_id` 的旧值。"""
    outcome = await channel_service.probe_config(
        db,
        agent_id=agent_id,
        kind=payload.kind,
        config=payload.config,
        channel_id=payload.channel_id,
    )
    AuditService(db).record(
        action="channel.probed",
        actor=principal_actor(principal),
        resource=f"agent:{agent_id}",
        decision="allow",
        reason="保存前连接检查",
        detail={
            "agent_id": agent_id,
            "kind": payload.kind,
            "channel_id": payload.channel_id,
            "ok": outcome.ok,
            "latency_ms": outcome.latency_ms,
        },
    )
    db.commit()
    return ChannelProbeResult(ok=outcome.ok, detail=outcome.detail, latency_ms=outcome.latency_ms)


@router.post(
    "/agents/{agent_id}/channels/{channel_id}/probe",
    response_model=ChannelProbeResult,
    responses=_ERRORS,
    summary="检查已保存渠道的连接",
)
async def probe_saved_channel(
    agent_id: str,
    channel_id: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    """强制刷新 access_token；凭据失效时返回 `ok=false`，不是 5xx。"""
    channel, outcome = await channel_service.probe_channel(db, agent_id, channel_id)
    AuditService(db).record(
        action="channel.probed",
        actor=principal_actor(principal),
        resource=f"channel:{channel_id}",
        decision="allow",
        reason="渠道连接检查",
        detail={
            "agent_id": agent_id,
            "kind": channel.kind,
            "channel_id": channel_id,
            "ok": outcome.ok,
            "latency_ms": outcome.latency_ms,
        },
    )
    db.commit()
    return ChannelProbeResult(ok=outcome.ok, detail=outcome.detail, latency_ms=outcome.latency_ms)


@router.post(
    "/agents/{agent_id}/channels/{channel_id}/messages",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=_ERRORS,
    summary="主动推送一条消息（不运行 Agent）",
)
async def push_channel_message(
    agent_id: str,
    channel_id: str,
    payload: ChannelPushRequest,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    """通知 / 定时提醒用：直接把文本发给外部用户，不创建会话、不跑模型。

    平台拒绝（凭据失效、用户不在可见范围）返回 502 `channel_delivery_failed`。
    """
    try:
        channel = await channel_service.push_message(
            db,
            agent_id=agent_id,
            channel_id=channel_id,
            external_user_id=payload.external_user_id,
            text=payload.text,
        )
    except DeliveryError as exc:
        raise AppError(ErrorCode.CHANNEL_DELIVERY_FAILED, str(exc)[:300], status_code=502) from exc
    AuditService(db).record(
        action="channel.pushed",
        actor=principal_actor(principal),
        resource=f"channel:{channel_id}",
        decision="allow",
        reason="主动推送消息",
        detail={
            "agent_id": agent_id,
            "kind": channel.kind,
            "channel_id": channel_id,
            "external_user_id": payload.external_user_id,
        },
    )
    db.commit()
    return None


@router.patch(
    "/agents/{agent_id}/channels/{channel_id}",
    response_model=ChannelRead,
    responses=_ERRORS,
    summary="更新渠道",
)
def update_channel(
    agent_id: str,
    channel_id: str,
    payload: ChannelUpdate,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    """密码字段传空字符串表示保持原值；其余字段按传入内容覆盖。"""
    channel = channel_service.update_channel(
        db,
        agent_id=agent_id,
        channel_id=channel_id,
        name=payload.name,
        config=payload.config,
        enabled=payload.enabled,
        actor=principal_actor(principal),
    )
    return _read(channel)


@router.delete(
    "/agents/{agent_id}/channels/{channel_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=_ERRORS,
    summary="删除渠道",
)
def delete_channel(
    agent_id: str,
    channel_id: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    channel_service.delete_channel(
        db,
        agent_id=agent_id,
        channel_id=channel_id,
        actor=principal_actor(principal),
    )
    return None

"""渠道实例的增删改查（管理面）。

所有写操作都要求 `SECRETS_KEY`：渠道配置里一定有平台凭据，没有密钥就
不能假装「先明文存着」。读接口只返回非敏感字段。
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.core.tenancy import current_tenant
from app.models.entities import Agent, Channel, ChannelEvent
from app.services.audit import AuditService
from app.services.channels import config as config_service
from app.services.channels.adapters import get_adapter


def _agent_or_404(db: Session, agent_id: str) -> Agent:
    agent = db.get(Agent, agent_id)
    if agent is None:
        raise AppError(ErrorCode.NOT_FOUND, "Agent not found", status_code=404)
    return agent


def _name(value: str) -> str:
    name = (value or "").strip()
    if not (1 <= len(name) <= 120):
        raise AppError(ErrorCode.VALIDATION_ERROR, "渠道名称长度必须是 1..120", status_code=422)
    return name


def list_channels(db: Session, agent_id: str) -> list[Channel]:
    _agent_or_404(db, agent_id)
    return list(db.scalars(select(Channel).where(Channel.agent_id == agent_id).order_by(Channel.created_at)).all())


def get_channel(db: Session, agent_id: str, channel_id: str) -> Channel:
    _agent_or_404(db, agent_id)
    channel = db.get(Channel, channel_id)
    if channel is None or channel.agent_id != agent_id:
        raise AppError(ErrorCode.NOT_FOUND, "渠道不存在", status_code=404)
    return channel


def list_events(db: Session, agent_id: str, channel_id: str, *, limit: int = 50) -> list[ChannelEvent]:
    """最近的回调记录：用于确认「平台到底有没有打进来」「回复有没有发出去」。"""
    get_channel(db, agent_id, channel_id)
    return list(
        db.scalars(
            select(ChannelEvent)
            .where(ChannelEvent.channel_id == channel_id)
            .order_by(ChannelEvent.created_at.desc())
            .limit(max(1, min(limit, 200)))
        ).all()
    )


def create_channel(
    db: Session,
    *,
    agent_id: str,
    kind: str,
    name: str,
    config: dict[str, Any],
    enabled: bool,
    actor: str,
) -> Channel:
    _agent_or_404(db, agent_id)
    adapter = get_adapter(kind)
    validated = adapter.validate(config)
    clean_name = _name(name)
    config_service.require_key()

    if db.scalars(select(Channel.id).where(Channel.agent_id == agent_id, Channel.name == clean_name)).first():
        raise AppError(ErrorCode.CONFLICT, "同名渠道已存在", status_code=409)

    channel = Channel(
        id=str(uuid4()),
        agent_id=agent_id,
        kind=adapter.kind,
        name=clean_name,
        config_json="{}",
        enabled=enabled,
    )
    # AAD 绑定渠道 id，所以先生成 id，再加密。
    channel.config_json = config_service.protect(
        current_tenant(),
        channel.id,
        validated,
        secret_fields=adapter.secret_fields,
    )
    db.add(channel)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise AppError(ErrorCode.CONFLICT, "同名渠道已存在", status_code=409) from exc

    AuditService(db).record(
        action="channel.created",
        actor=actor,
        resource=f"channel:{channel.id}",
        decision="allow",
        reason=f"创建{adapter.label}渠道",
        detail={"agent_id": agent_id, "kind": kind, "name": clean_name},
    )
    db.commit()
    db.refresh(channel)
    return channel


def update_channel(
    db: Session,
    *,
    agent_id: str,
    channel_id: str,
    name: str | None = None,
    config: dict[str, Any] | None = None,
    enabled: bool | None = None,
    actor: str,
) -> Channel:
    channel = get_channel(db, agent_id, channel_id)
    adapter = get_adapter(channel.kind)

    if name is not None:
        clean_name = _name(name)
        duplicate = db.scalars(
            select(Channel.id).where(
                Channel.agent_id == agent_id,
                Channel.name == clean_name,
                Channel.id != channel.id,
            )
        ).first()
        if duplicate:
            raise AppError(ErrorCode.CONFLICT, "同名渠道已存在", status_code=409)
        channel.name = clean_name

    if enabled is not None:
        channel.enabled = enabled

    if config is not None:
        config_service.require_key()
        existing = config_service.decrypt(
            channel.tenant_id,
            channel.id,
            channel.config_json,
            secret_fields=adapter.secret_fields,
        )
        merged = {**existing, **config}
        merged = config_service.merge_secrets(existing, merged, secret_fields=adapter.secret_fields)
        validated = adapter.validate(merged)
        channel.config_json = config_service.protect(
            channel.tenant_id,
            channel.id,
            validated,
            secret_fields=adapter.secret_fields,
        )

    AuditService(db).record(
        action="channel.updated",
        actor=actor,
        resource=f"channel:{channel.id}",
        decision="allow",
        reason="更新渠道配置",
        detail={
            "agent_id": agent_id,
            "kind": channel.kind,
            "name": channel.name,
            "enabled": channel.enabled,
        },
    )
    db.commit()
    db.refresh(channel)
    return channel


def delete_channel(db: Session, *, agent_id: str, channel_id: str, actor: str) -> None:
    channel = get_channel(db, agent_id, channel_id)
    kind = channel.kind
    name = channel.name
    db.delete(channel)
    AuditService(db).record(
        action="channel.deleted",
        actor=actor,
        resource=f"channel:{channel_id}",
        decision="allow",
        reason="删除渠道",
        detail={"agent_id": agent_id, "kind": kind, "name": name},
    )
    db.commit()

"""公开回调入口：验签 → 去重 → 立即 200 → 后台跑 Agent → 主动推送。

为什么不是同步回复：钉钉/企业微信/微信都只给几秒回执时间，而一次 Agent
运行可能几十秒。同步做会让平台判定超时并重试，用户收到的是「暂无回复」。

为什么先写 `channel_events` 再处理：平台重试不需要我们「猜」是不是重复，
唯一约束会直接拒绝第二条；这是幂等，而不是尽力而为。
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

from fastapi import BackgroundTasks
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.tenancy import reset_tenant, set_tenant
from app.db.session import SessionLocal
from app.db.tenancy import INCLUDE_ALL_TENANTS
from app.models.entities import Channel, ChannelEvent, now_utc
from app.services.audit import AuditService
from app.services.channels import config as config_service
from app.services.channels.adapters import get_adapter
from app.services.channels.core import handle_inbound, session_channel_name
from app.services.channels.types import (
    ChannelDeliveryError,
    InboundEvent,
    VerificationChallenge,
)
from app.services.rate_limit import hit_limit

logger = logging.getLogger(__name__)

_MAX_EVENT_ID = 200
_ERROR_MAX_CHARS = 500


def load_public_channel(db: Session, channel_id: str) -> Channel:
    """公开回调没有身份，只能按 id 查；查完立刻把租户上下文切过去。

    `include_all_tenants` 是显式声明：这里是「用不可猜的渠道 id 定位租户」的
    唯一入口，其余查询仍然受 ORM 租户过滤保护。
    """
    channel = db.scalars(
        select(Channel).where(Channel.id == channel_id).execution_options(**{INCLUDE_ALL_TENANTS: True})
    ).first()
    if channel is None:
        raise AppError(ErrorCode.NOT_FOUND, "渠道不存在", status_code=404)
    return channel


def _enabled_or_404(channel: Channel) -> None:
    if not channel.enabled:
        raise AppError(ErrorCode.NOT_FOUND, "渠道不存在", status_code=404)


def verify_channel(
    db: Session,
    channel_id: str,
    *,
    query: Mapping[str, str],
) -> VerificationChallenge:
    channel = load_public_channel(db, channel_id)
    _enabled_or_404(channel)
    token = set_tenant(channel.tenant_id)
    try:
        adapter = get_adapter(channel.kind)
        config = config_service.decrypt(
            channel.tenant_id,
            channel.id,
            channel.config_json,
            secret_fields=adapter.secret_fields,
        )
        challenge = adapter.verify(config, query=query)
    finally:
        reset_tenant(token)
    if challenge is None:
        raise AppError(ErrorCode.NOT_FOUND, "该渠道不支持 URL 验证", status_code=404)
    return challenge


async def _enforce_channel_rate_limit(channel_id: str) -> None:
    retry_after = await hit_limit(
        f"channel:{channel_id}",
        limit=settings.channel_rate_limit_per_minute,
    )
    if retry_after is None:
        return
    wait = int(retry_after) + 1
    raise AppError(
        ErrorCode.RATE_LIMITED,
        f"渠道回调过于频繁，请 {wait} 秒后重试",
        status_code=429,
        headers={"Retry-After": str(wait)},
    )


async def ingest_webhook(
    db: Session,
    channel_id: str,
    *,
    headers: Mapping[str, str],
    query: Mapping[str, str],
    body: bytes,
    background_tasks: BackgroundTasks,
) -> object:
    """返回平台适配器的即时应答；消息处理交给 BackgroundTasks。"""
    channel = load_public_channel(db, channel_id)
    _enabled_or_404(channel)
    token = set_tenant(channel.tenant_id)
    try:
        adapter = get_adapter(channel.kind)
        config = config_service.decrypt(
            channel.tenant_id,
            channel.id,
            channel.config_json,
            secret_fields=adapter.secret_fields,
        )
        event = adapter.parse(config, headers=headers, query=query, body=body)
        if event is None:
            return adapter.ack()

        await _enforce_channel_rate_limit(channel.id)

        record = ChannelEvent(
            channel_id=channel.id,
            event_id=event.event_id[:_MAX_EVENT_ID],
            status="received",
        )
        db.add(record)
        try:
            db.commit()
        except IntegrityError:
            # 平台重试：已经收过同一条消息，直接回成功，不再跑一次 Agent。
            db.rollback()
            return adapter.ack()

        background_tasks.add_task(process_channel_event, channel.tenant_id, channel.id, event)
        return adapter.ack()
    finally:
        reset_tenant(token)


def _safe_error(exc: BaseException) -> str:
    """只保留可安全落库的摘要：不带 URL、不带响应原文、不带消息正文。"""
    if isinstance(exc, AppError):
        return f"{exc.code}: {exc.message}"[:_ERROR_MAX_CHARS]
    if isinstance(exc, ChannelDeliveryError):
        return f"delivery: {exc}"[:_ERROR_MAX_CHARS]
    return f"{type(exc).__name__}"[:_ERROR_MAX_CHARS]


def _mark_event(
    tenant_id: str,
    channel_id: str,
    event_id: str,
    *,
    status: str,
    error: str = "",
    conversation_id: str | None = None,
    run_id: str | None = None,
    audit: bool = False,
) -> None:
    token = set_tenant(tenant_id)
    try:
        with SessionLocal() as db:
            record = db.scalars(
                select(ChannelEvent).where(
                    ChannelEvent.channel_id == channel_id,
                    ChannelEvent.event_id == event_id[:_MAX_EVENT_ID],
                )
            ).first()
            if record is None:
                return
            record.status = status
            record.error = error
            if conversation_id:
                record.conversation_id = conversation_id
            if run_id:
                record.run_id = run_id
            record.updated_at = now_utc()
            if audit:
                resource = f"conversation:{conversation_id}" if conversation_id else f"channel:{channel_id}"
                AuditService(db).record(
                    action="channel.inbound",
                    actor=f"channel:{channel_id}",
                    resource=resource,
                    # 这里不是授权判定：失败是运行/投递失败，不是策略拒绝。
                    decision="allow",
                    reason=f"平台入站消息（{status}）",
                    detail={
                        "channel_id": channel_id,
                        "event_id": record.event_id,
                        "conversation_id": conversation_id,
                        "run_id": run_id,
                        "status": status,
                    },
                )
            db.commit()
    finally:
        reset_tenant(token)


async def process_channel_event(
    tenant_id: str,
    channel_id: str,
    event: InboundEvent,
) -> None:
    """后台任务：跑 Agent 并用平台接口主动推送回复。"""
    token = set_tenant(tenant_id)
    try:
        conversation_id = ""
        run_id = ""
        reply = ""
        adapter = None
        config: dict[str, Any] = {}

        with SessionLocal() as db:
            channel = db.get(Channel, channel_id)
            if channel is None or not channel.enabled:
                _mark_event(
                    tenant_id,
                    channel_id,
                    event.event_id,
                    status="failed",
                    error="渠道已停用",
                    audit=True,
                )
                return
            adapter = get_adapter(channel.kind)
            config = config_service.decrypt(
                channel.tenant_id,
                channel.id,
                channel.config_json,
                secret_fields=adapter.secret_fields,
            )

            try:
                conversation, run_id, reply = await handle_inbound(
                    db,
                    agent_id=channel.agent_id,
                    text=event.text,
                    external_user_id=event.external_user_id,
                    channel=session_channel_name(channel.kind, channel.id),
                    # 审计里的 actor 用渠道实例的 id，而不是会话用的渠道名。
                    channel_id=channel.id,
                )
                # 先取出 id：session 关闭后 ORM 对象可能已过期/分离。
                conversation_id = conversation.id
            except Exception as exc:  # noqa: BLE001 - 后台任务不能把异常抛给服务器
                if isinstance(exc, AppError):
                    logger.warning(
                        "channel agent run failed",
                        extra={
                            "fields": {
                                "channel_id": channel.id,
                                "code": exc.code,
                            }
                        },
                    )
                else:
                    logger.exception(
                        "channel agent run crashed",
                        extra={"fields": {"channel_id": channel.id}},
                    )
                _mark_event(
                    tenant_id,
                    channel_id,
                    event.event_id,
                    status="failed",
                    error=_safe_error(exc),
                    audit=True,
                )
                return

        assert adapter is not None
        try:
            await adapter.send(config, event, reply)
        except Exception as exc:  # noqa: BLE001
            if isinstance(exc, ChannelDeliveryError):
                logger.warning(
                    "channel delivery failed",
                    extra={
                        "fields": {
                            "channel_id": channel_id,
                            "error_type": type(exc).__name__,
                            "code": exc.code,
                        }
                    },
                )
            else:
                logger.warning(
                    "channel delivery crashed",
                    extra={
                        "fields": {
                            "channel_id": channel_id,
                            "error_type": type(exc).__name__,
                        }
                    },
                )
            _mark_event(
                tenant_id,
                channel_id,
                event.event_id,
                status="delivery_failed",
                error=_safe_error(exc),
                conversation_id=conversation_id or None,
                run_id=run_id or None,
                audit=True,
            )
            return

        _mark_event(
            tenant_id,
            channel_id,
            event.event_id,
            status="succeeded",
            conversation_id=conversation_id or None,
            run_id=run_id or None,
            audit=True,
        )
    finally:
        reset_tenant(token)

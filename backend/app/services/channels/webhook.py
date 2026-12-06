"""公开回调入口：验签 → 去重 → 立即 200 → 后台跑 Agent → 主动推送。

为什么不是同步回复：钉钉/企业微信/微信都只给几秒回执时间，而一次 Agent
运行可能几十秒。同步做会让平台判定超时并重试，用户收到的是「暂无回复」。

为什么先写 `channel_events` 再处理：平台重试不需要我们「猜」是不是重复，
唯一约束会直接拒绝第二条；这是幂等，而不是尽力而为。

调度（并发闸门 / 超时 / 聚合 / 切分）在 `prism_gateway` 里，这里只做
属于宿主的部分：租户、去重、审计、会话、跑 Agent。
"""

from __future__ import annotations

import logging
from collections.abc import Mapping

from fastapi import BackgroundTasks
from prism_gateway import (
    Admission,
    BusyError,
    DeliveryError,
    GatewayError,
    GatewayResponse,
    InboundMessage,
    MessageEvent,
    VerificationChallenge,
)
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.tenancy import reset_tenant, set_tenant
from app.db.session import SessionLocal
from app.db.tenancy import INCLUDE_ALL_TENANTS
from app.models.entities import Channel, ChannelEvent, now_utc
from app.services.audit.service import AuditService
from app.services.channels import runtime
from app.services.channels.core import (
    handle_inbound,
    session_channel_name,
    should_ignore_group,
    unsupported_reply,
)
from app.services.channels.media import download_images
from app.services.governance.rate_limit import hit_limit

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
    headers: Mapping[str, str] | None = None,
) -> VerificationChallenge:
    channel = load_public_channel(db, channel_id)
    _enabled_or_404(channel)
    token = set_tenant(channel.tenant_id)
    try:
        impl = runtime.channel_from_row(channel)
        try:
            challenge = impl.verify(query=query, headers=headers or {})
        except GatewayError as exc:
            raise runtime.to_app_error(exc) from exc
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
) -> GatewayResponse:
    """返回平台适配器的即时应答；消息处理交给后台任务。"""
    channel = load_public_channel(db, channel_id)
    _enabled_or_404(channel)
    token = set_tenant(channel.tenant_id)
    admission = None
    try:
        impl = runtime.channel_from_row(channel)
        try:
            verification = impl.verify_callback(headers=headers, body=body)
            if verification is not None:
                return verification
            message = impl.parse_inbound(headers=headers, query=query, body=body)
        except GatewayError as exc:
            raise runtime.to_app_error(exc) from exc
        if message is None:
            return impl.ack()

        # 群聊默认只有被 @ 才处理；策略在宿主侧，适配器只报告 is_group/mentioned。
        if should_ignore_group(message, settings.channel_group_activation):
            return impl.ack()

        await _enforce_channel_rate_limit(channel.id)

        manager = runtime.get_manager()
        manager.attach(impl)
        try:
            admission = manager.admission(channel.id)
        except BusyError as exc:
            # 队列/在飞满了就把背压显式回给平台：它比我们先知道要重试。
            raise AppError(
                ErrorCode.RATE_LIMITED,
                "渠道消息处理已满，请稍后重试",
                status_code=503,
                headers={"Retry-After": "1"},
            ) from exc

        record = ChannelEvent(
            channel_id=channel.id,
            event_id=message.event_id[:_MAX_EVENT_ID],
            status="received",
        )
        db.add(record)
        try:
            db.commit()
        except IntegrityError:
            # 平台重试：已经收过同一条消息，直接回成功，不再跑一次 Agent。
            db.rollback()
            admission.release()
            return impl.ack()

        background_tasks.add_task(
            process_channel_event,
            channel.tenant_id,
            channel.id,
            message,
            admission,
        )
        return impl.ack()
    finally:
        reset_tenant(token)


def _safe_error(exc: BaseException) -> str:
    """只保留可安全落库的摘要：不带 URL、不带响应原文、不带消息正文。"""
    if isinstance(exc, AppError):
        return f"{exc.code}: {exc.message}"[:_ERROR_MAX_CHARS]
    if isinstance(exc, DeliveryError):
        return f"delivery: {exc}"[:_ERROR_MAX_CHARS]
    return f"{type(exc).__name__}"[:_ERROR_MAX_CHARS]


def mark_event(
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
    message: InboundMessage,
    admission: Admission,
) -> None:
    """后台任务：跑 Agent（走 manager 的超时与聚合）并用平台接口主动推送回复。"""
    token = set_tenant(tenant_id)
    try:
        context: dict[str, str] = {}
        # manager.run 会在自己的 finally 里释放名额；没走到它（渠道停用、
        # 建实例失败、DB 抛错）就必须由这里还回去，否则名额会永久泄漏，
        # 该渠道之后的回调全是 503。
        handed_off = False
        try:
            with SessionLocal() as db:
                channel = db.get(Channel, channel_id)
                if channel is None or not channel.enabled:
                    mark_event(
                        tenant_id,
                        channel_id,
                        message.event_id,
                        status="failed",
                        error="渠道已停用",
                        audit=True,
                    )
                    return

                impl = runtime.attached_channel(channel)
                manager = runtime.get_manager()

                async def processor(inbound: InboundMessage):
                    image_urls = await download_images(impl, inbound)
                    if inbound.unsupported_parts and not inbound.text.strip() and not image_urls:
                        # 非文本消息：不跑 Agent、不建会话，回一句可解释的话。
                        yield MessageEvent.text(unsupported_reply(inbound.unsupported_parts))
                        yield MessageEvent.completed()
                        return
                    try:
                        conversation, run_id, reply = await handle_inbound(
                            db,
                            agent_id=channel.agent_id,
                            text=inbound.text,
                            external_user_id=inbound.external_user_id,
                            channel=session_channel_name(channel.kind, channel.id),
                            # 审计里的 actor 用渠道实例的 id，而不是会话用的渠道名。
                            channel_id=channel.id,
                            image_urls=image_urls,
                        )
                    except Exception as exc:
                        _log_run_failure(channel.id, exc)
                        yield MessageEvent.error(_safe_error(exc))
                        return
                    # 先取出 id：session 关闭后 ORM 对象可能已过期/分离。
                    context["conversation_id"] = conversation.id
                    context["run_id"] = run_id
                    yield MessageEvent.text(reply)
                    yield MessageEvent.completed()

                handed_off = True
                result = await manager.run(admission, message, processor)
        finally:
            if not handed_off:
                admission.release()

        if not result.ok:
            mark_event(
                tenant_id,
                channel_id,
                message.event_id,
                status="failed",
                error=result.error,
                conversation_id=context.get("conversation_id"),
                run_id=context.get("run_id"),
                audit=True,
            )
            return

        try:
            await manager.deliver(message, result.reply)
        except Exception as exc:
            _log_delivery_failure(channel_id, exc)
            mark_event(
                tenant_id,
                channel_id,
                message.event_id,
                status="delivery_failed",
                error=_safe_error(exc),
                conversation_id=context.get("conversation_id"),
                run_id=context.get("run_id"),
                audit=True,
            )
            return

        mark_event(
            tenant_id,
            channel_id,
            message.event_id,
            status="succeeded",
            conversation_id=context.get("conversation_id"),
            run_id=context.get("run_id"),
            audit=True,
        )
    finally:
        reset_tenant(token)


def _log_run_failure(channel_id: str, exc: BaseException) -> None:
    if isinstance(exc, AppError):
        logger.warning(
            "channel agent run failed",
            extra={"fields": {"channel_id": channel_id, "code": exc.code}},
        )
    else:
        logger.exception(
            "channel agent run crashed",
            extra={"fields": {"channel_id": channel_id}},
        )


def _log_delivery_failure(channel_id: str, exc: BaseException) -> None:
    if isinstance(exc, DeliveryError):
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
            extra={"fields": {"channel_id": channel_id, "error_type": type(exc).__name__}},
        )

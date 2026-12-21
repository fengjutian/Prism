"""规则驱动的主动关怀决策层。

P0 刻意不让模型自行决定外发：事件与显式规则匹配后，默认进入人工复核；
管理员必须显式把策略设为 ``auto`` 才会直接投递。每次允许或抑制都落为
Decision，确保“为什么联系/为什么没联系”可追溯。
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
from datetime import UTC, datetime, time, timedelta
from string import Formatter
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.core.tenancy import reset_tenant, set_tenant
from app.db.session import SessionLocal
from app.models.entities import (
    Agent,
    Channel,
    ProactiveDecision,
    ProactiveEvent,
    ProactivePolicy,
    now_utc,
)
from app.services.audit.service import AuditService
from app.services.channels.service import push_message

logger = logging.getLogger(__name__)
FINAL_EVENT_STATUSES = {"processed", "failed"}
ACTIVE_DECISION_STATUSES = {"pending", "sending", "sent"}
FEEDBACK_VALUES = {"helpful", "not_helpful", "too_frequent", "irrelevant"}


def _clean_text(value: str, label: str, limit: int) -> str:
    result = (value or "").strip()
    if not result or len(result) > limit:
        raise AppError(ErrorCode.VALIDATION_ERROR, f"{label}长度必须是 1..{limit}", status_code=422)
    return result


def _clock(value: str) -> str:
    try:
        time.fromisoformat(value)
    except ValueError as exc:
        raise AppError(ErrorCode.VALIDATION_ERROR, "静默时段必须是 HH:MM", status_code=422) from exc
    return value


def _timezone(value: str) -> str:
    try:
        ZoneInfo(value)
    except ZoneInfoNotFoundError as exc:
        raise AppError(ErrorCode.VALIDATION_ERROR, "未知时区", status_code=422) from exc
    return value


def create_policy(db: Session, *, actor: str, **values) -> ProactivePolicy:
    agent = db.get(Agent, values["agent_id"])
    channel = db.get(Channel, values["channel_id"])
    if agent is None or channel is None or channel.agent_id != agent.id:
        raise AppError(ErrorCode.NOT_FOUND, "Agent 或渠道不存在", status_code=404)
    mode = values.get("delivery_mode", "review")
    if mode not in {"review", "auto"}:
        raise AppError(ErrorCode.VALIDATION_ERROR, "delivery_mode 只能是 review 或 auto", status_code=422)
    policy = ProactivePolicy(
        agent_id=agent.id,
        channel_id=channel.id,
        name=_clean_text(values["name"], "名称", 120),
        event_type=_clean_text(values["event_type"], "事件类型", 80),
        external_user_id=_clean_text(values["external_user_id"], "外部用户", 120),
        message_template=_clean_text(values["message_template"], "消息模板", 2000),
        conditions=values.get("conditions") or {},
        delivery_mode=mode,
        timezone=_timezone(values.get("timezone", "UTC")),
        quiet_start=_clock(values.get("quiet_start", "22:00")),
        quiet_end=_clock(values.get("quiet_end", "08:00")),
        min_interval_minutes=max(0, min(int(values.get("min_interval_minutes", 240)), 43200)),
        daily_limit=max(1, min(int(values.get("daily_limit", 2)), 100)),
        dedupe_window_minutes=max(1, min(int(values.get("dedupe_window_minutes", 1440)), 43200)),
        enabled=bool(values.get("enabled", False)),
        created_by=actor,
    )
    db.add(policy)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise AppError(ErrorCode.CONFLICT, "同名主动关怀策略已存在", status_code=409) from exc
    AuditService(db).record(
        action="proactive.policy.created",
        actor=actor,
        resource=f"proactive_policy:{policy.id}",
        decision="allow",
        reason="创建主动关怀策略",
        detail={"agent_id": agent.id, "delivery_mode": mode, "enabled": policy.enabled},
    )
    db.commit()
    db.refresh(policy)
    return policy


def list_policies(db: Session) -> list[ProactivePolicy]:
    return list(db.scalars(select(ProactivePolicy).order_by(ProactivePolicy.created_at.desc())).all())


def get_policy(db: Session, policy_id: str) -> ProactivePolicy:
    policy = db.get(ProactivePolicy, policy_id)
    if policy is None:
        raise AppError(ErrorCode.NOT_FOUND, "主动关怀策略不存在", status_code=404)
    return policy


def set_policy_enabled(db: Session, policy_id: str, enabled: bool, *, actor: str) -> ProactivePolicy:
    policy = get_policy(db, policy_id)
    policy.enabled = enabled
    AuditService(db).record(
        action="proactive.policy.updated",
        actor=actor,
        resource=f"proactive_policy:{policy.id}",
        decision="allow",
        reason="启用主动关怀策略" if enabled else "停用主动关怀策略",
        detail={"enabled": enabled},
    )
    db.commit()
    db.refresh(policy)
    return policy


def emit_event(
    db: Session,
    *,
    event_key: str,
    event_type: str,
    subject_user_id: str = "",
    payload: dict | None = None,
) -> ProactiveEvent:
    event = ProactiveEvent(
        event_key=_clean_text(event_key, "事件键", 160),
        event_type=_clean_text(event_type, "事件类型", 80),
        subject_user_id=(subject_user_id or "")[:120],
        payload=payload or {},
    )
    db.add(event)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = db.scalars(select(ProactiveEvent).where(ProactiveEvent.event_key == event.event_key)).first()
        if existing is None:
            raise
        return existing
    db.refresh(event)
    return event


def _conditions_match(conditions: dict, payload: dict) -> bool:
    """P0 只支持安全、可解释的等值/集合条件，不执行表达式或脚本。"""
    for key, expected in conditions.items():
        actual = payload.get(key)
        if isinstance(expected, list):
            if actual not in expected:
                return False
        elif actual != expected:
            return False
    return True


def _in_quiet_hours(policy: ProactivePolicy, moment: datetime) -> bool:
    local = moment.astimezone(ZoneInfo(policy.timezone)).time().replace(tzinfo=None)
    start = time.fromisoformat(policy.quiet_start)
    end = time.fromisoformat(policy.quiet_end)
    if start == end:
        return False
    return start <= local < end if start < end else local >= start or local < end


def _render(template: str, payload: dict) -> str:
    fields = {field for _, field, _, _ in Formatter().parse(template) if field}
    missing = sorted(field for field in fields if field not in payload)
    if missing:
        raise ValueError(f"消息模板缺少字段：{', '.join(missing)}")
    return template.format_map({key: str(value) for key, value in payload.items()})[:2000]


def _dedupe_key(policy: ProactivePolicy, event: ProactiveEvent, moment: datetime) -> str:
    bucket = int(moment.timestamp() // max(60, policy.dedupe_window_minutes * 60))
    material = f"{policy.id}:{event.event_key}:{bucket}"
    return hashlib.sha256(material.encode()).hexdigest()


def _suppression_reason(db: Session, policy: ProactivePolicy, moment: datetime) -> str | None:
    if _in_quiet_hours(policy, moment):
        return f"静默时段 {policy.quiet_start}-{policy.quiet_end}（{policy.timezone}）"
    since = moment - timedelta(minutes=policy.min_interval_minutes)
    recent = db.scalars(
        select(ProactiveDecision.id)
        .where(
            ProactiveDecision.policy_id == policy.id,
            ProactiveDecision.status.in_(ACTIVE_DECISION_STATUSES),
            ProactiveDecision.created_at >= since,
        )
        .limit(1)
    ).first()
    if recent:
        return f"频率抑制：{policy.min_interval_minutes} 分钟内已有主动任务"
    local = moment.astimezone(ZoneInfo(policy.timezone))
    local_start = datetime.combine(local.date(), time.min, tzinfo=local.tzinfo).astimezone(UTC)
    count = db.scalar(
        select(func.count())
        .select_from(ProactiveDecision)
        .where(
            ProactiveDecision.policy_id == policy.id,
            ProactiveDecision.status.in_(ACTIVE_DECISION_STATUSES),
            ProactiveDecision.created_at >= local_start,
        )
    )
    if int(count or 0) >= policy.daily_limit:
        return f"每日上限：已达到 {policy.daily_limit} 次"
    return None


def evaluate_event(
    db: Session, event: ProactiveEvent, *, moment: datetime | None = None
) -> list[ProactiveDecision]:
    now = moment or now_utc()
    decisions: list[ProactiveDecision] = []
    policies = db.scalars(
        select(ProactivePolicy).where(
            ProactivePolicy.enabled.is_(True),
            ProactivePolicy.event_type == event.event_type,
        )
    ).all()
    for policy in policies:
        if event.subject_user_id and event.subject_user_id != policy.external_user_id:
            continue
        if not _conditions_match(policy.conditions or {}, event.payload or {}):
            continue
        dedupe = _dedupe_key(policy, event, now)
        if db.scalars(
            select(ProactiveDecision.id).where(
                ProactiveDecision.policy_id == policy.id,
                ProactiveDecision.dedupe_key == dedupe,
            )
        ).first():
            continue
        reason = _suppression_reason(db, policy, now)
        status = "suppressed" if reason else ("pending" if policy.delivery_mode == "review" else "approved")
        try:
            message = _render(policy.message_template, event.payload or {})
        except ValueError as exc:
            status, reason, message = "suppressed", str(exc), ""
        decision = ProactiveDecision(
            policy_id=policy.id,
            event_id=event.id,
            dedupe_key=dedupe,
            status=status,
            explanation=reason
            or ("规则匹配，等待人工复核" if status == "pending" else "规则匹配且策略允许自动投递"),
            rendered_message=message,
        )
        db.add(decision)
        decisions.append(decision)
    event.status = "processed"
    event.processed_at = now
    db.commit()
    for decision in decisions:
        db.refresh(decision)
    return decisions


async def deliver_decision(db: Session, decision_id: str, *, actor: str) -> ProactiveDecision:
    decision = db.get(ProactiveDecision, decision_id)
    if decision is None:
        raise AppError(ErrorCode.NOT_FOUND, "主动任务不存在", status_code=404)
    if decision.status not in {"pending", "approved", "failed"}:
        raise AppError(ErrorCode.CONFLICT, "主动任务当前状态不可投递", status_code=409)
    policy = get_policy(db, decision.policy_id)
    decision.status = "sending"
    db.commit()
    try:
        await push_message(
            db,
            agent_id=policy.agent_id,
            channel_id=policy.channel_id,
            external_user_id=policy.external_user_id,
            text=decision.rendered_message,
        )
    except Exception as exc:
        decision.status = "failed"
        decision.error = str(exc)[:300]
        db.commit()
        raise
    decision.status = "sent"
    decision.error = ""
    decision.sent_at = now_utc()
    AuditService(db).record(
        action="proactive.sent",
        actor=actor,
        resource=f"proactive_decision:{decision.id}",
        decision="allow",
        reason=decision.explanation,
        detail={"policy_id": policy.id, "channel_id": policy.channel_id},
    )
    db.commit()
    db.refresh(decision)
    return decision


def cancel_decision(db: Session, decision_id: str, *, actor: str) -> ProactiveDecision:
    decision = db.get(ProactiveDecision, decision_id)
    if decision is None:
        raise AppError(ErrorCode.NOT_FOUND, "主动任务不存在", status_code=404)
    if decision.status not in {"pending", "approved"}:
        raise AppError(ErrorCode.CONFLICT, "只有待发送任务可以撤销", status_code=409)
    decision.status = "cancelled"
    decision.cancelled_at = now_utc()
    AuditService(db).record(
        action="proactive.cancelled",
        actor=actor,
        resource=f"proactive_decision:{decision.id}",
        decision="allow",
        reason="人工撤销主动任务",
    )
    db.commit()
    db.refresh(decision)
    return decision


def record_feedback(db: Session, decision_id: str, feedback: str, *, actor: str) -> ProactiveDecision:
    if feedback not in FEEDBACK_VALUES:
        raise AppError(ErrorCode.VALIDATION_ERROR, "反馈值不合法", status_code=422)
    decision = db.get(ProactiveDecision, decision_id)
    if decision is None:
        raise AppError(ErrorCode.NOT_FOUND, "主动任务不存在", status_code=404)
    decision.feedback = feedback
    AuditService(db).record(
        action="proactive.feedback",
        actor=actor,
        resource=f"proactive_decision:{decision.id}",
        decision="allow",
        reason="记录主动关怀效果反馈",
        detail={"feedback": feedback},
    )
    db.commit()
    db.refresh(decision)
    return decision


def list_decisions(db: Session, *, limit: int = 100) -> list[ProactiveDecision]:
    return list(
        db.scalars(select(ProactiveDecision).order_by(ProactiveDecision.created_at.desc()).limit(limit)).all()
    )


async def process_queued_events(*, limit: int = 50) -> int:
    with SessionLocal() as db:
        rows = db.execute(
            select(ProactiveEvent.id, ProactiveEvent.tenant_id)
            .where(ProactiveEvent.status == "queued")
            .order_by(ProactiveEvent.created_at)
            .limit(limit)
            .execution_options(include_all_tenants=True)
        ).all()
    processed = 0
    for event_id, tenant_id in rows:
        token = set_tenant(tenant_id)
        try:
            with SessionLocal() as db:
                event = db.get(ProactiveEvent, event_id)
                if event is None or event.status != "queued":
                    continue
                decisions = evaluate_event(db, event)
                for decision in decisions:
                    if decision.status == "approved":
                        await deliver_decision(db, decision.id, actor="system:proactive")
                processed += 1
        except Exception:
            logger.exception("proactive event processing failed", extra={"fields": {"event_id": event_id}})
            with SessionLocal() as db:
                event = db.get(ProactiveEvent, event_id)
                if event is not None:
                    event.status = "failed"
                    event.processed_at = now_utc()
                    db.commit()
        finally:
            reset_tenant(token)
    return processed


async def proactive_loop() -> None:
    logger.info("proactive care worker started")
    while True:
        try:
            await process_queued_events()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("proactive care tick failed")
        await asyncio.sleep(5)

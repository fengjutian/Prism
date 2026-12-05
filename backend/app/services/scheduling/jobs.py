"""定时任务的领域逻辑：路由与 Agent 工具共用同一套。

## 为什么从路由里抽出来

`cronjob.*` 工具要能被模型调用，而原先的创建 / 更新 / 删除逻辑全部内联在
`api/v1/execution/cron.py` 的路由函数里。工具如果照样写一份，就会出现两套校验、
两套审计文案——半年后没人说得清「模型建的任务」和「人建的任务」到底差在哪。

抽出来之后：路由只是 HTTP 适配层（权限、404、响应模型），
工具只是模型适配层（参数校验、作用域限制），**行为只有一份**。
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.models.entities import Conversation, CronJob, now_utc
from app.services.audit.service import AuditService
from app.services.scheduling.cron import CronError, next_run, parse_schedule

logger = logging.getLogger(__name__)

MAX_PROMPT_CHARS = 30_000
MAX_NAME_CHARS = 120
MAX_SCHEDULE_CHARS = 120


def next_run_at(schedule: str) -> datetime:
    """把非法表达式转成 422，而不是 500。"""
    try:
        return next_run(parse_schedule(schedule.strip()), now_utc())
    except CronError as exc:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"cron 表达式非法：{exc}",
            status_code=422,
        ) from exc


def _validate_conversation(db: Session, conversation_id: str) -> None:
    if db.get(Conversation, conversation_id) is None:
        raise AppError(
            ErrorCode.NOT_FOUND, "Conversation 不存在", status_code=404,
            details={"id": conversation_id},
        )


def get_job(db: Session, job_id: str) -> CronJob:
    job = db.get(CronJob, job_id)
    if job is None:
        raise AppError(
            ErrorCode.NOT_FOUND, "定时任务不存在", status_code=404, details={"id": job_id}
        )
    return job


def list_jobs(
    db: Session, *, agent_id: str, limit: int, offset: int
) -> tuple[list[CronJob], int]:
    total = (
        db.scalar(select(func.count()).select_from(CronJob).where(CronJob.agent_id == agent_id))
        or 0
    )
    items = list(
        db.scalars(
            select(CronJob)
            .where(CronJob.agent_id == agent_id)
            .order_by(CronJob.created_at.desc(), CronJob.id)
            .limit(limit)
            .offset(offset)
        ).all()
    )
    return items, total


def create_job(
    db: Session,
    *,
    agent_id: str,
    name: str,
    prompt: str,
    schedule: str,
    conversation_id: str | None,
    enabled: bool,
    actor: str,
) -> CronJob:
    if conversation_id is not None:
        _validate_conversation(db, conversation_id)
    job = CronJob(
        agent_id=agent_id,
        conversation_id=conversation_id,
        name=(name or "scheduled job")[:MAX_NAME_CHARS],
        prompt=prompt,
        schedule=schedule.strip()[:MAX_SCHEDULE_CHARS],
        enabled=enabled,
        next_run_at=next_run_at(schedule),
    )
    db.add(job)
    db.flush()
    AuditService(db).record(
        action="cron.create",
        actor=actor,
        resource=f"cron:{job.id}",
        decision="allow",
        reason="创建定时任务",
        detail={"agent_id": agent_id, "schedule": job.schedule, "enabled": job.enabled},
    )
    db.commit()
    db.refresh(job)
    return job


def update_job(
    db: Session,
    job: CronJob,
    *,
    name: str | None = None,
    prompt: str | None = None,
    schedule: str | None = None,
    conversation_id: str | None = None,
    enabled: bool | None = None,
    actor: str,
) -> CronJob:
    if name is not None:
        job.name = name
    if prompt is not None:
        job.prompt = prompt
    if schedule is not None:
        job.schedule = schedule.strip()
        job.next_run_at = next_run_at(schedule)
    if conversation_id is not None:
        _validate_conversation(db, conversation_id)
        job.conversation_id = conversation_id
    if enabled is not None:
        job.enabled = enabled
        # 重新启用时把下次执行时间挪到未来，避免"一开就补跑一堆"
        if enabled and job.next_run_at <= now_utc():
            job.next_run_at = next_run_at(job.schedule)

    AuditService(db).record(
        action="cron.update",
        actor=actor,
        resource=f"cron:{job.id}",
        decision="allow",
        reason="更新定时任务",
        detail={"schedule": job.schedule, "enabled": job.enabled},
    )
    db.commit()
    db.refresh(job)
    return job


def delete_job(db: Session, job: CronJob, *, actor: str) -> None:
    AuditService(db).record(
        action="cron.delete",
        actor=actor,
        resource=f"cron:{job.id}",
        decision="allow",
        reason="删除定时任务",
        detail={"agent_id": job.agent_id, "schedule": job.schedule},
    )
    db.delete(job)
    db.commit()


def job_summary(job: CronJob) -> dict[str, Any]:
    """给模型看的最小字段集：不含 prompt 全文（可能很长），也不含租户信息。"""
    return {
        "id": job.id,
        "name": job.name,
        "schedule": job.schedule,
        "enabled": job.enabled,
        "next_run_at": job.next_run_at.isoformat() if job.next_run_at else None,
        "last_run_at": job.last_run_at.isoformat() if job.last_run_at else None,
        "last_status": job.last_status,
        "conversation_id": job.conversation_id,
        "prompt_preview": (job.prompt or "")[:200],
    }

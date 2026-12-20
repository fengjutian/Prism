"""自动备份调度（系统级循环）。

**为什么不塞进租户级 cron 表。** `services/scheduling/scheduler.py` 跑的是
「租户自己排的 Agent 提示词」，每条任务都带 agent_id / conversation_id。
系统级备份不是这种任务：它没有 Agent、没有提示词，跑的是平台自己的导出流程。
硬塞进去要么造一条假 Agent，要么给 `CronJob` 加一堆可空字段——都会污染既有模型。

**「到点」怎么判。** 复用 `cron.next_run_expression()` **反查**：把当前这一分钟
往前挪一分钟，问「下一个触发点是不是就是当前这一分钟」。不另写一套表达式语义，
也不需要额外的状态表；进程重启后立刻对齐排期（重启前错过的那一分钟不补跑）。

**同一分钟不重复备份。** 判据是**存储里已经有这一分钟的对象**：备份的 key 里
带时间戳，同一分钟的备份落在同一个 key 上。与其另设一个「上次跑过」的计数器，
不如让备份本身幂等——重复触发只是把同一个 key 重写一遍。
（这个判据还有一个附带好处：上一次备份失败时对象没落地，下一轮会**重试**。）

**一个租户失败不影响其他租户。** 每个租户单独 try，失败只记日志；失败本身
写进 `BackupRun.status` 与 `backup.failed` 审计——备份失败必须**看得见**，
不能只留一行日志。
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.tenancy import reset_tenant, set_tenant
from app.db.session import SessionLocal
from app.models.entities import BackupRun, Tenant, now_utc
from app.services.audit.service import AuditService
from app.services.backup.service import export_tenant
from app.services.backup.store import as_utc, backup_key, prune_backups, write_backup
from app.services.identity.tenants import STATUS_ACTIVE
from app.services.operations.leader_lease import leader_lease
from app.services.scheduling.cron import CronError, next_run_expression
from app.services.storage import StorageBackend, get_storage_backend

logger = logging.getLogger(__name__)

# 触发来源：手动（界面点）/ 自动（调度循环）。
TRIGGER_MANUAL = "manual"
TRIGGER_SCHEDULED = "scheduled"

# 执行状态机：pending → running → succeeded / failed。
STATUS_PENDING = "pending"
STATUS_RUNNING = "running"
STATUS_SUCCEEDED = "succeeded"
STATUS_FAILED = "failed"

# 自动备份没有登录人，审计主体写 system。
SYSTEM_ACTOR = "system"


def _minute_floor(moment: datetime) -> datetime:
    """截到整分钟：cron 的判定粒度就是分钟。"""
    return as_utc(moment).replace(second=0, microsecond=0)


def _schedule_matches(moment: datetime) -> bool:
    """当前这一分钟是不是 cron 表达式命中的那一分钟。

    口径：把这一分钟往前挪一分钟，问「下一个触发点是不是就是当前这一分钟」。
    复用 `cron.next_run_expression()`，不另写一套表达式语义。
    """
    expression = (settings.backup_schedule_cron or "").strip()
    if not expression:
        return False
    try:
        return next_run_expression(expression, moment - timedelta(minutes=1)) == moment
    except CronError:
        logger.warning(
            "自动备份的 cron 表达式非法，本轮跳过",
            extra={"fields": {"expression": expression}},
        )
        return False


def _active_tenant_ids(db: Session) -> list[str]:
    """要备份的租户：全部**启用中**的租户（停用的租户不备份）。"""
    return list(db.scalars(select(Tenant.id).where(Tenant.status == STATUS_ACTIVE).order_by(Tenant.id)).all())


def perform_backup(
    db: Session,
    tenant_id: str,
    *,
    trigger: str = TRIGGER_MANUAL,
    actor: str = SYSTEM_ACTOR,
    backend: StorageBackend | None = None,
    moment: datetime | None = None,
) -> BackupRun:
    """给一个租户跑一次备份：导出 → 写到存储后端 → 落一条执行记录。

    **失败不抛异常**：失败写进 `BackupRun.status` 与 `backup.failed` 审计，
    调用方自己决定怎么呈现（接口抛错、调度循环只记日志）。

    `moment` 是**备份对象 key 里的时间戳**。自动调度传「排期命中的那一分钟」，
    于是同一分钟重复触发会落在同一个 key 上（幂等）；手动备份留空，用真实时间。
    """
    token = set_tenant(tenant_id)
    started = now_utc()
    run = BackupRun(
        tenant_id=tenant_id,
        trigger=trigger,
        status=STATUS_RUNNING,
        started_at=started,
        attempts=1,
    )
    db.add(run)
    db.commit()
    run_id = run.id
    try:
        payload = export_tenant(db)
        store = backend if backend is not None else get_storage_backend()
        key, size = write_backup(store, tenant_id, payload, moment or started)
        run.storage_key = key
        run.size_bytes = size
        run.status = STATUS_SUCCEEDED
        run.finished_at = now_utc()
        AuditService(db).record(
            action="backup.succeeded",
            actor=actor,
            resource=f"tenant:{tenant_id}",
            decision="allow",
            reason="备份完成",
            detail={
                "run_id": run_id,
                "trigger": trigger,
                "storage_key": key,
                "size_bytes": size,
            },
        )
        db.commit()
        # 保留策略：只在成功之后做——失败的备份没有对象落地，不该占份数。
        prune_backups(store, tenant_id, settings.backup_retention)
    except Exception as exc:
        logger.exception(
            "backup failed",
            extra={"fields": {"tenant_id": tenant_id, "trigger": trigger}},
        )
        db.rollback()
        failed = db.get(BackupRun, run_id)
        if failed is None:
            failed = BackupRun(
                id=run_id,
                tenant_id=tenant_id,
                trigger=trigger,
                status=STATUS_FAILED,
                started_at=started,
                attempts=1,
            )
            db.add(failed)
        failed.status = STATUS_FAILED
        failed.error = str(exc)[:500]
        failed.finished_at = now_utc()
        AuditService(db).record(
            action="backup.failed",
            actor=actor,
            resource=f"tenant:{tenant_id}",
            decision=None,
            reason=f"备份失败：{exc}"[:500],
            detail={"run_id": run_id, "trigger": trigger, "error": failed.error},
        )
        db.commit()
        run = failed
    finally:
        reset_tenant(token)
    return run


async def run_due_backups(*, now: datetime | None = None) -> list[str]:
    """到点就给每个启用中的租户跑一次备份，返回本次**实际跑过**的租户 id。

    - 默认关闭（`backup_schedule_enabled=false`）时什么都不做；
    - 这一分钟不命中 cron 表达式时什么都不做；
    - 这一分钟已经备份过（存储里已有同名对象）时跳过；
    - 一个租户失败不影响其他租户。
    """
    if not settings.backup_schedule_enabled:
        return []
    moment = _minute_floor(now or now_utc())
    if not _schedule_matches(moment):
        return []

    try:
        backend: StorageBackend | None = get_storage_backend()
    except Exception:
        logger.exception("取不到存储后端")
        backend = None

    with SessionLocal() as db:
        tenant_ids = _active_tenant_ids(db)

    attempted: list[str] = []
    for tenant_id in tenant_ids:
        try:
            if backend is not None and backend.exists(backup_key(tenant_id, moment)):
                # 这一分钟已经备份过了：不重复写。
                continue
            with SessionLocal() as db:
                perform_backup(
                    db,
                    tenant_id,
                    trigger=TRIGGER_SCHEDULED,
                    backend=backend,
                    moment=moment,
                )
        except Exception:
            logger.exception(
                "scheduled backup crashed",
                extra={"fields": {"tenant_id": tenant_id}},
            )
        attempted.append(tenant_id)
    return attempted


async def scheduler_loop() -> None:
    """后台轮询。由 lifespan 启动，退出时取消。

    形态照 `services/scheduling/scheduler.py` 的 `scheduler_loop`：一轮失败不影响下一轮，
    取消（进程退出）立刻抛出。
    """
    logger.info(
        "backup scheduler started",
        extra={
            "fields": {
                "tick_seconds": settings.backup_schedule_tick_seconds,
                "cron": settings.backup_schedule_cron,
            }
        },
    )
    while True:
        try:
            async with leader_lease(
                "backup_scheduler",
                ttl_seconds=max(30.0, settings.backup_schedule_tick_seconds * 3),
            ) as leader:
                if leader:
                    await run_due_backups()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("backup tick failed")
        await asyncio.sleep(max(1.0, settings.backup_schedule_tick_seconds))

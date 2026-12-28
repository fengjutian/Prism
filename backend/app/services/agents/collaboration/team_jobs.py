"""Durable, single-host team dispatch. Never serialize credentials or replay an uncertain tool."""

import asyncio
import logging
import os
import socket
from contextvars import ContextVar
from functools import partial
from importlib import import_module
from uuid import uuid4

from fastapi import Response
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.request_context import principal_key_id_var, principal_var, run_id_var
from app.core.security import ANONYMOUS_ADMIN, WRITE_AGENTS, principal_for
from app.core.tenancy import reset_tenant, set_tenant
from app.db.session import SessionLocal
from app.models.entities import ApiKey, PasswordSession, Run, TeamJob, User, now_utc
from app.schemas.dto import TeamRun
from app.services.agents.collaboration.team_runtime import jobs, launching
from app.services.agents.recovery.task_recovery import dead_worker, recover, recoverable
from app.services.governance.approvals import ApprovalRequired
from app.services.identity.tenants import assert_tenant_active, resolve_membership

_load_team = partial(import_module, "app.api.v1.identity.team")

job_run = ContextVar("team_job_run", default="")
logger = logging.getLogger(__name__)


def enqueue(db, session_id, team_id, principal, message):
    old = db.get(TeamJob, session_id)
    if old and old.status in {"queued", "running", "interrupted"}:
        raise AppError(ErrorCode.CONFLICT, "协作任务已在队列中", status_code=409)
    if old:
        db.delete(old)
        db.flush()
    rid = f"run_{uuid4().hex}"
    db.add(
        TeamJob(
            session_id=session_id,
            team_id=team_id,
            key_id=principal.key_id,
            user_id=principal.user_id or "",
            method=principal.auth_method,
            run_id=rid,
            message=message,
            status="queued",
            host=socket.gethostname(),
            pid=os.getpid(),
        )
    )
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise AppError(ErrorCode.CONFLICT, "协作任务已在队列中", status_code=409) from exc
    return rid


def restored_principal(db, job):
    assert_tenant_active(db, job.tenant_id)
    if job.method == "none" and not settings.auth_enabled and job.key_id == ANONYMOUS_ADMIN.key_id:
        return ANONYMOUS_ADMIN
    if job.method == "api_key":
        key = db.get(ApiKey, job.key_id)
        if not key or not key.enabled or (key.user_id or "") != job.user_id:
            return None
        principal = principal_for(
            key_id=key.id,
            name=key.name,
            role=key.role,
            tenant_id=job.tenant_id,
            user_id=job.user_id,
            platform_admin=bool(key.is_platform_admin),
        )
    elif job.method == "password":
        user = db.get(User, job.user_id)
        if not user or user.subject != job.key_id or not user.password_hash:
            return None
        if not db.scalar(
            select(PasswordSession.id)
            .where(
                PasswordSession.user_id == user.id,
                PasswordSession.created_at <= job.created_at,
                PasswordSession.expires_at > now_utc(),
            )
            .limit(1)
        ):
            return None
        principal = principal_for(
            key_id=user.subject,
            name=user.display_name or user.subject,
            role="viewer",
            auth_method="password",
            tenant_id=job.tenant_id,
            user_id=user.id,
            platform_admin=user.is_platform_admin,
        )
    else:
        return None
    return resolve_membership(db, principal)


async def run_job(tenant, sid, rid, pid, initial=None, ready=None, expected="queued"):
    _board_run = _load_team()._board_run
    run_team = _load_team().run_team

    tenant_token = set_tenant(tenant)
    ready = ready or asyncio.get_running_loop().create_future()
    token = launching.set(ready)
    run_token = job_run.set(rid)
    outcome = "failed"
    claimed = False
    try:
        with SessionLocal() as db:
            claim = db.execute(
                update(TeamJob)
                .where(
                    TeamJob.session_id == sid,
                    TeamJob.run_id == rid,
                    TeamJob.pid == pid,
                    TeamJob.status == expected,
                )
                .values(status="running", pid=os.getpid(), host=socket.gethostname())
            )
            claimed = claim.rowcount == 1
            db.commit()
            if not claimed:
                raise AppError(ErrorCode.CONFLICT, "任务已由其他进程领取", status_code=409)
            job = db.get(TeamJob, sid)
            principal = initial or restored_principal(db, job)
            if not principal or not principal.can(WRITE_AGENTS):
                raise AppError(ErrorCode.FORBIDDEN, "原凭据不可用，已停止恢复", status_code=403)
            principal_var.set(principal)
            principal_key_id_var.set(principal.key_id)
            run_id_var.set(rid)
            latest = _board_run(db, principal, job.team_id, sid)
            existing = db.get(Run, rid)
            if existing:
                if existing.status != "running":
                    outcome = existing.status
                    return
                if latest != existing or not recoverable(existing):
                    outcome = "uncertain"
                    return
                await recover(db, existing)
            else:
                if latest and latest.status in {"running", "waiting_approval"}:
                    outcome = "uncertain"
                    return
                await run_team(
                    job.team_id, TeamRun(message=job.message, conversation_id=sid), Response(), principal, db
                )
            outcome = db.get(Run, rid).status
            if not ready.done():
                ready.set_result(rid)
    except ApprovalRequired:
        outcome = "waiting_approval"
    except asyncio.CancelledError:
        outcome = "interrupted"
        raise
    except Exception as exc:
        if initial and not ready.done():
            ready.set_exception(exc)
        else:
            logger.exception("Team job interrupted: %s", rid)
    finally:
        try:
            if claimed:
                with SessionLocal() as db:
                    if outcome in {"failed", "uncertain"} and initial is None:
                        db.execute(
                            update(Run)
                            .where(Run.id == rid, Run.status == "running")
                            .values(
                                status="failed",
                                finished_at=now_utc(),
                                error_code="recovery_required",
                                error_message="无法确认原授权或执行结果，任务已停止。请核实记录后再继续。",
                            )
                        )
                    db.execute(
                        update(TeamJob)
                        .where(TeamJob.run_id == rid, TeamJob.pid == os.getpid())
                        .values(
                            status=outcome,
                            message=TeamJob.message if outcome == "interrupted" else "",
                            pid=0 if outcome == "interrupted" else os.getpid(),
                        )
                    )
                    db.commit()
        finally:
            launching.reset(token)
            job_run.reset(run_token)
            reset_tenant(tenant_token)
            jobs.pop(sid, None)
            if not ready.done():
                ready.cancel()


async def resume_jobs():
    with SessionLocal() as db:
        rows = db.execute(
            select(
                TeamJob.tenant_id, TeamJob.session_id, TeamJob.run_id, TeamJob.pid, TeamJob.host, TeamJob.status
            )
            .where(TeamJob.status.in_(["queued", "running", "interrupted"]), TeamJob.host == socket.gethostname())
            .order_by(TeamJob.created_at)
            .execution_options(include_all_tenants=True)
        ).all()
    for tenant, sid, rid, pid, host, status in rows:
        if sid in jobs or (status != "interrupted" and not dead_worker(host, pid)):
            continue
        if len(jobs) >= 8:
            break
        jobs[sid] = asyncio.create_task(run_job(tenant, sid, rid, pid, expected=status))


async def worker_loop():
    try:
        while True:
            try:
                await resume_jobs()
            except Exception:
                logger.exception("Failed to scan team queue")
            await asyncio.sleep(10)
    finally:
        tasks = list(jobs.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

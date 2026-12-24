"""Durable tenant evaluation queue. Never replay an interrupted external request."""

import asyncio
import logging
import time
from datetime import datetime, timedelta

from fastapi import Response
from sqlalchemy import select, update

from app.api.v1.agents.conversations import create_conversation
from app.api.v1.conversations.messages import send_message
from app.core.config import settings
from app.core.request_context import headless_run_var, principal_key_id_var, principal_var
from app.core.security import WRITE_AGENTS, principal_for
from app.core.tenancy import reset_tenant, set_tenant
from app.db.result import affected_rows
from app.db.session import SessionLocal
from app.evals.alerts import deliver_one, record_alert
from app.models.entities import ApiKey, EvaluationJob, EvaluationSuite, Run, now_utc
from app.schemas.dto import ConversationCreate, MessageCreate, SendMessageResponse
from app.services.governance.rate_limit import enforce_rate_limit
from app.services.identity.tenants import assert_tenant_active, resolve_membership
from app.services.identity.users import resolve_principal_user
from app.services.scheduling.cron import next_run_expression

logger = logging.getLogger(__name__)


def dispatch_due(now: datetime):
    with SessionLocal() as db:
        plans = db.scalars(
            select(EvaluationJob)
            .where(EvaluationJob.status == "scheduled", EvaluationJob.next_at <= now)
            .order_by(EvaluationJob.next_at)
            .limit(50)
            .execution_options(include_all_tenants=True)
        ).all()
        for plan in plans:
            schedule = plan.schedule
            if not schedule:
                # 没有 cron 表达式就算不出下次执行时间。这条计划直接跳过，
                # 不能让它把整批 dispatch 掀翻（旧代码会在这里抛 CronError）。
                continue
            token = set_tenant(plan.tenant_id)
            try:
                claimed = db.execute(
                    update(EvaluationJob)
                    .where(
                        EvaluationJob.id == plan.id,
                        EvaluationJob.tenant_id == plan.tenant_id,
                        EvaluationJob.status == "scheduled",
                        EvaluationJob.next_at == plan.next_at,
                    )
                    .values(next_at=next_run_expression(schedule, now))
                    .execution_options(synchronize_session=False)
                )
                if affected_rows(claimed) != 1:
                    continue
                active = db.scalar(
                    select(EvaluationJob.id).where(
                        EvaluationJob.plan_id == plan.id,
                        EvaluationJob.status.in_(["queued", "running"]),
                    )
                )
                if not active:
                    db.add(
                        EvaluationJob(
                            tenant_id=plan.tenant_id,
                            plan_id=plan.id,
                            suite_id=plan.suite_id,
                            agent_id=plan.agent_id,
                            key_id=plan.key_id,
                            user_id=plan.user_id,
                            threshold=plan.threshold,
                            status="queued",
                        )
                    )
            finally:
                reset_tenant(token)
        db.commit()


async def execute_case(job_id: str, case: dict):
    with SessionLocal() as db:
        job = db.get(EvaluationJob, job_id)
        if not job or job.status != "running":
            raise RuntimeError("inactive")
        assert_tenant_active(db, job.tenant_id)
        key = db.get(ApiKey, job.key_id)
        if not key or not key.enabled or key.user_id != job.user_id:
            raise PermissionError
        principal = principal_for(
            key_id=key.id,
            name=key.name,
            role=key.role,
            tenant_id=job.tenant_id,
            user_id=key.user_id,
            platform_admin=bool(key.is_platform_admin),
        )
        principal = resolve_membership(db, resolve_principal_user(db, principal))
        if not principal.can(WRITE_AGENTS):
            raise PermissionError
        await enforce_rate_limit(key.id)
        user_token = principal_var.set(principal)
        key_token = principal_key_id_var.set(key.id)
        headless = headless_run_var.set(True)
        try:
            conversation = create_conversation(
                job.agent_id, ConversationCreate(title="Evaluation", mode="ask"), principal, db
            )
            started = time.monotonic()
            response = await send_message(
                conversation.id, MessageCreate(content=case["prompt"], mode="ask"), Response(), principal, db
            )
            ms = round((time.monotonic() - started) * 1000)
            if not isinstance(response, SendMessageResponse):
                raise RuntimeError("missing response")
            run = db.get(Run, response.run_id)
            if not run or run.conversation_id != conversation.id or run.status != "succeeded":
                raise RuntimeError("invalid run")
            answer = response.assistant_message.content
            expect = case["expect"]
            checks = {
                "contains": all(s in answer for s in expect["contains"]),
                "not_contains": all(s not in answer for s in expect["not_contains"]),
                "min_tool_calls": run.tool_calls >= expect.get("min_tool_calls", 0),
                "max_tool_calls": run.tool_calls <= expect.get("max_tool_calls", run.tool_calls),
                "max_duration_ms": ms <= expect.get("max_duration_ms", ms),
            }
            return {
                "name": case["name"],
                "runId": run.id,
                "model": run.model,
                "ms": ms,
                "failures": [code for code, ok in checks.items() if not ok],
            }
        finally:
            headless_run_var.reset(headless)
            principal_key_id_var.reset(key_token)
            principal_var.reset(user_token)


async def process_job(job_id: str, tenant: str):
    token = set_tenant(tenant)
    try:
        with SessionLocal() as db:
            changed = db.execute(
                update(EvaluationJob)
                .where(
                    EvaluationJob.id == job_id,
                    EvaluationJob.tenant_id == tenant,
                    EvaluationJob.status == "queued",
                )
                .values(status="running")
            )
            if affected_rows(changed) != 1:
                return
            job = db.get(EvaluationJob, job_id)
            if job is None:
                return
            suite = db.get(EvaluationSuite, job.suite_id)
            if suite is None:
                return
            cases = suite.content["cases"]
            threshold = job.threshold
            db.commit()
        results = []
        for case in cases:
            try:
                result = await asyncio.wait_for(execute_case(job_id, case), timeout=900)
            except Exception:
                result = {"name": case["name"], "failures": ["execution"], "ms": None}
            results.append(result)
            status = "running"
            if "execution" in result["failures"]:
                status = "failed"
            elif len(results) == len(cases):
                passed = sum(not r["failures"] for r in results)
                status = "passed" if passed * 100 >= threshold * len(cases) else "failed"
            with SessionLocal() as db:
                changed = db.execute(
                    update(EvaluationJob)
                    .where(
                        EvaluationJob.id == job_id,
                        EvaluationJob.tenant_id == tenant,
                        EvaluationJob.status == "running",
                    )
                    .values(results=results, status=status)
                )
                if affected_rows(changed) == 1 and status != "running":
                    alert_job = db.get(EvaluationJob, job_id)
                    if alert_job is not None:
                        record_alert(db, alert_job)
                db.commit()
                if affected_rows(changed) != 1 or status != "running":
                    return
    finally:
        reset_tenant(token)


async def tick():
    now = now_utc()
    cutoff = now - timedelta(minutes=20)
    # Idle polling must not take SQLite's writer lock. Claim each stale
    # job conditionally so a concurrent heartbeat/completion wins the race.
    with SessionLocal() as db:
        stale = db.execute(
            select(EvaluationJob.id, EvaluationJob.tenant_id)
            .where(EvaluationJob.status == "running", EvaluationJob.updated_at < cutoff)
            .limit(50)
            .execution_options(include_all_tenants=True)
        ).all()
    for job_id, tenant in stale:
        token = set_tenant(tenant)
        try:
            with SessionLocal() as db:
                changed = db.execute(
                    update(EvaluationJob)
                    .where(
                        EvaluationJob.id == job_id,
                        EvaluationJob.tenant_id == tenant,
                        EvaluationJob.status == "running",
                        EvaluationJob.updated_at < cutoff,
                    )
                    .values(status="failed")
                )
                if not affected_rows(changed):
                    continue
                record_alert(db, db.get(EvaluationJob, job_id), timeout=True)
                db.commit()
        finally:
            reset_tenant(token)
    try:
        await deliver_one()
    except Exception:
        logger.warning("Evaluation alert delivery failed")
    if settings.cron_enabled:
        dispatch_due(now)
    with SessionLocal() as db:
        row = db.execute(
            select(EvaluationJob.id, EvaluationJob.tenant_id)
            .where(EvaluationJob.status == "queued")
            .order_by(EvaluationJob.created_at)
            .limit(1)
            .execution_options(include_all_tenants=True)
        ).first()
    if row:
        await process_job(*row)


async def evaluation_loop():
    while True:
        try:
            await tick()
        except Exception:
            logger.exception("Evaluation queue tick failed")
        await asyncio.sleep(5)

"""Single-host restart recovery; only safe checkpoints can be claimed."""

import asyncio
from app.api.v1.conversations.outbox import schedule_due
import logging
from types import SimpleNamespace

from sqlalchemy import select

from app.api.v1.conversations.messages import recover_task
from app.core.request_context import principal_key_id_var, principal_var
from app.core.security import WRITE_AGENTS
from app.core.tenancy import reset_tenant, set_tenant
from app.db.session import SessionLocal
from app.models.entities import Agent, Run
from app.services.agents.task_recovery import MARK, recoverable
from app.services.agents.team_jobs import restored_principal
from app.services.execution.run_stream import get_run_hub
from app.services.governance import abac

log = logging.getLogger(__name__)


async def resume_one(tenant, rid):
    token = set_tenant(tenant)
    try:
        with SessionLocal() as db:
            run = db.get(Run, rid)
            if not recoverable(run) or not (run.chat_controls or {}).get("unattended"):
                return
            identity = run.checkpoint[0][MARK].get("resume_as")
            if not identity or run.parent_run_id:
                return
            owner = SimpleNamespace(
                tenant_id=tenant,
                key_id=run.key_id,
                created_at=run.started_at,
                method=identity["method"],
                user_id=identity["user_id"],
            )
            principal = restored_principal(db, owner)
            if not principal or not principal.can(WRITE_AGENTS):
                return
            p = principal_var.set(principal)
            k = principal_key_id_var.set(principal.key_id)
            try:
                agent = db.get(Agent, run.agent_id)
                if not agent:
                    return
                abac.enforce_agent_use(db, principal, agent=agent)
                await recover_task(run.conversation_id, rid, principal, db)
            finally:
                principal_key_id_var.reset(k)
                principal_var.reset(p)
    except Exception:
        log.exception("Automatic resume skipped or interrupted for run %s", rid)
    finally:
        reset_tenant(token)


async def resume_loop():
    active = {}
    attempted = set()
    try:
        while True:
            await asyncio.sleep(10)
            try:
                schedule_due()
                with SessionLocal() as db:
                    rows = db.execute(
                        select(Run.tenant_id, Run.id, Run.chat_controls["unattended"].as_boolean())
                        .where(Run.status == "running", Run.parent_run_id.is_(None))
                        .execution_options(include_all_tenants=True)
                    ).all()
                attempted.intersection_update(rid for _, rid, _ in rows)
                for tenant, rid, enabled in rows:
                    channel = get_run_hub().get(rid)
                    if channel and channel.task and not channel.task.done():
                        channel.publish({"type": "task.heartbeat", "run_id": rid})
                    elif enabled and rid not in attempted and len(active) < 3:
                        with SessionLocal() as db:
                            run = db.scalar(
                                select(Run)
                                .where(Run.id == rid, Run.tenant_id == tenant)
                                .execution_options(include_all_tenants=True)
                            )
                            if not recoverable(run):
                                continue
                        attempted.add(rid)
                        task = asyncio.create_task(resume_one(tenant, rid))
                        active[rid] = task
                        task.add_done_callback(lambda _, key=rid: active.pop(key, None))
            except Exception:
                log.exception("Chat recovery scan failed")
    finally:
        tasks = list(active.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

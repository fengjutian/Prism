"""Single-host restart recovery; only safe checkpoints can be claimed."""

import asyncio
import logging
import time
from types import SimpleNamespace

from sqlalchemy import select

from app.api.v1.conversations.messages import recover_task
from app.api.v1.conversations.outbox import schedule_due
from app.core.request_context import principal_key_id_var, principal_var
from app.core.security import WRITE_AGENTS
from app.core.tenancy import reset_tenant, set_tenant
from app.db.session import SessionLocal
from app.models.entities import Agent, Run
from app.services.agents.collaboration.team_jobs import restored_principal
from app.services.agents.recovery.task_recovery import MARK, recoverable
from app.services.agents.runtime.chat_limits import private_turn
from app.services.execution.run_stream import get_run_hub
from app.services.governance import abac

log = logging.getLogger(__name__)


def _snapshot_key(run):
    marker = run.checkpoint[0][MARK]
    return (run.checkpoint_iteration, marker.get("revision"), marker.get("host"), marker.get("pid"))


async def resume_one(tenant, rid, *, expected=None):
    token = set_tenant(tenant)
    try:
        with SessionLocal() as db:
            run = db.get(Run, rid)
            if not recoverable(run) or not (run.chat_controls or {}).get("unattended"):
                return
            if private_turn(run) or (expected is not None and expected != _snapshot_key(run)):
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


def _claim_attempt(attempts, key, revision, now):
    """Retry transient handoff failures at most three times per safe boundary."""
    previous, count, due = attempts.get(key, (revision, 0, 0))
    if previous != revision:
        count, due = 0, 0
    if count >= 3 or now < due:
        return False
    attempts[key] = (revision, count + 1, now + 30 * (2**count))
    return True


async def resume_loop():
    active = {}
    attempted = {}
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
                running = {(tenant, rid) for tenant, rid, _ in rows}
                attempted = {key: value for key, value in attempted.items() if key in running}
                for tenant, rid, enabled in rows:
                    channel = get_run_hub().get(rid)
                    if channel and channel.task and not channel.task.done():
                        channel.publish({"type": "task.heartbeat", "run_id": rid})
                    elif enabled and (tenant, rid) not in active and len(active) < 3:
                        with SessionLocal() as db:
                            run = db.scalar(
                                select(Run)
                                .where(Run.id == rid, Run.tenant_id == tenant)
                                .execution_options(include_all_tenants=True)
                            )
                            if not recoverable(run):
                                continue
                            if private_turn(run) or not run.checkpoint[0][MARK].get("resume_as"):
                                continue
                            revision = _snapshot_key(run)
                        if not _claim_attempt(attempted, (tenant, rid), revision, time.monotonic()):
                            continue
                        task = asyncio.create_task(resume_one(tenant, rid, expected=revision))
                        active[tenant, rid] = task
                        task.add_done_callback(lambda _, key=(tenant, rid): active.pop(key, None))
            except Exception:
                log.exception("Chat recovery scan failed")
    finally:
        tasks = list(active.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

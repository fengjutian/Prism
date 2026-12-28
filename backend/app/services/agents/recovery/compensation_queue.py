"""Durable same-host retries. Never replay a rejected file precondition."""

import logging
import socket
import time
from types import SimpleNamespace

from sqlalchemy import select

from app.core.tenancy import reset_tenant, set_tenant
from app.db.session import SessionLocal
from app.models.entities import Run
from app.services.agents.collaboration.team_jobs import restored_principal
from app.services.agents.recovery.file_compensation import compensate_failure

log = logging.getLogger(__name__)
KEY = "_file_compensation"


def process_pending(tenant, rid):
    token = set_tenant(tenant)
    try:
        with SessionLocal() as db:
            row = db.scalar(select(Run).where(Run.id == rid).with_for_update())
            job = (row.chat_controls or {}).get(KEY) if row else None
            if not job or job["state"] != "pending" or job["host"] != socket.gethostname():
                return
            if row.status != "failed" or job["due"] > time.time():
                return
            attempt = job["attempt"] + 1
            job = {**job, "attempt": attempt, "due": int(time.time()) + 30 * 2**attempt}
            if attempt >= 3:
                job["state"] = "exhausted"
            row.chat_controls = {**row.chat_controls, KEY: job}
            db.commit()
            owner = SimpleNamespace(
                tenant_id=tenant,
                key_id=row.key_id,
                created_at=row.started_at,
                method=job["method"],
                user_id=job["user_id"],
            )
            principal = restored_principal(db, owner)
            if principal:
                compensate_failure(db, rid, principal, attempt=attempt)
    finally:
        reset_tenant(token)


def retry_due():
    pending = Run.chat_controls[KEY]
    with SessionLocal() as db:
        rows = db.execute(
            select(Run.tenant_id, Run.id)
            .where(
                Run.status == "failed",
                pending["state"].as_string() == "pending",
                pending["host"].as_string() == socket.gethostname(),
                pending["due"].as_integer() <= int(time.time()),
            )
            .order_by(Run.finished_at, Run.id)
            .limit(10)
            .execution_options(include_all_tenants=True)
        ).all()
    for tenant, rid in rows:
        try:
            process_pending(tenant, rid)
        except Exception:
            log.exception("File compensation retry interrupted for run %s", rid)

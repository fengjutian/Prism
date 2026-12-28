import asyncio
from datetime import timedelta
from unittest.mock import AsyncMock

from app.core.config import settings
from app.db.session import SessionLocal
from app.evals.faults import Fault, FaultPlan
from app.models.entities import ExecutorJob, now_utc
from app.services.execution import executor_jobs as jobs


def test_expired_worker_cannot_revive_or_publish(client, monkeypatch):
    monkeypatch.setattr(settings, "executor_job_max_attempts", 3)
    with SessionLocal() as db:
        ident = jobs.enqueue(db, {}).id
    assert jobs._claim(ident, "default", "node-a")
    assert not jobs._heartbeat(ident, "default", "node-a")
    with SessionLocal() as db:
        db.get(ExecutorJob, ident).lease_expires_at = now_utc() - timedelta(seconds=60)
        db.commit()
    assert jobs._heartbeat(ident, "default", "node-a")
    jobs._finish(ident, "default", "node-a", status="succeeded", result={"stale": True})
    jobs._recover_stale()
    assert jobs._claim(ident, "default", "node-b")
    assert jobs._heartbeat(ident, "default", "node-a")
    jobs._finish(ident, "default", "node-a", status="failed")
    jobs._finish(ident, "default", "node-b", status="succeeded", result={"ok": True})
    with SessionLocal() as db:
        row = db.get(ExecutorJob, ident)
        assert (row.status, row.result, row.attempts) == ("succeeded", {"ok": True}, 2)


def test_same_worker_gets_fresh_claim_token(monkeypatch):
    tokens = []

    def claim(job, tenant, owner):
        tokens.append(owner)
        return False

    monkeypatch.setattr(jobs, "_claim", claim)
    for _ in range(2):
        asyncio.run(jobs.process_job("same", "default", "node"))
    assert len(set(tokens)) == 2


def test_failed_heartbeat_cancels_executor(client, monkeypatch):
    plan = FaultPlan([Fault(target="database", attempt=1, kind="unavailable")])
    stopped = asyncio.Event()

    async def wait_until_cancelled(**kwargs):
        try:
            await asyncio.sleep(20)
        finally:
            stopped.set()

    monkeypatch.setattr(settings, "executor_job_heartbeat_seconds", 0.5)
    monkeypatch.setattr(jobs, "_heartbeat", lambda *_: plan.hit("database"))
    monkeypatch.setattr(jobs.ExecutorClient, "run", AsyncMock(side_effect=wait_until_cancelled))
    with SessionLocal() as db:
        ident = jobs.enqueue(db, {}).id
    asyncio.run(jobs.process_job(ident, "default", "node"))
    plan.verify()
    assert stopped.is_set()
    with SessionLocal() as db:
        assert db.get(ExecutorJob, ident).status == "failed"

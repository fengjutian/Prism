import multiprocessing
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.db.session import SessionLocal
from app.models.entities import AuditLog, MediaJob, Run, ToolInvocation, ToolReceipt, now_utc
from app.services.media import video_provider
from app.services.tooling.core.receipts import reserve


def test_effect_review(client, agent, monkeypatch, tenant_key):
    with SessionLocal() as db:
        run = Run(id="run_probe", agent_id=agent["id"], status="failed", finished_at=now_utc())
        call = ToolInvocation(
            run_id=run.id, agent_id=agent["id"], tool_name="media.generate_video", status="failed"
        )
        db.add_all([run, call])
        db.flush()
        ident = call.id
        db.add(ToolReceipt(id="one", invocation_id=ident, run_id=run.id, resource=""))
        db.add(
            MediaJob(
                run_id=run.id,
                agent_id=agent["id"],
                invocation_id=ident,
                status="running",
                provider="http",
                provider_job_id="external",
            )
        )
        db.commit()
    root = "/api/v1/runs/run_probe/effects"
    path = f"{root}/{ident}"
    assert client.get(root).json()[0]["review"] is None
    other = {"Authorization": f"Bearer {tenant_key('other')}"}
    assert client.post(path + "/probe", headers=other).status_code == 404
    monkeypatch.setattr(video_provider, "configured", lambda: True)
    poll = Mock(return_value={"status": "succeeded", "video": b"private"})
    monkeypatch.setattr(video_provider, "poll_video", poll)
    assert client.post(path + "/probe").json() == {"evidence": "succeeded"}
    poll.assert_called_once_with("external")
    decision = {"verdict": "applied", "evidence": "ticket-12"}
    assert client.post(path + "/review", json=decision, headers=other).status_code == 404
    assert client.post(path + "/review", json=decision).status_code == 200
    assert client.post(path + "/review", json={**decision, "verdict": "not_applied"}).status_code == 409
    assert client.get(root).json()[0]["review"] == "applied"
    with SessionLocal() as db:
        assert db.get(ToolInvocation, ident).status == "failed"
        assert len(db.scalars(select(AuditLog).where(AuditLog.action == "tool.effect.review")).all()) == 1


def _reserve_once(db):
    call = ToolInvocation(
        tenant_id="default", run_id="run_shared", tool_name="remote.create", arguments={"item": 1}, status="denied"
    )
    db.add(call)
    db.flush()
    return reserve(db, call, SimpleNamespace(execution_type="mcp", read_only=False))


def _worker(url, barrier, result, stop):
    engine = create_engine(url)
    with Session(engine) as db:
        barrier.wait(timeout=45)
        try:
            _reserve_once(db)
        except AppError as exc:
            result.put(exc.status_code)
            return
        result.put("claimed")
        stop.wait(timeout=60)


def test_worker_faults(tmp_path):
    url = "sqlite:///" + (tmp_path / "race.db").as_posix()
    engine = create_engine(url)
    ToolInvocation.__table__.create(engine)
    ToolReceipt.__table__.create(engine)
    ctx = multiprocessing.get_context("spawn")
    barrier, result, stop = ctx.Barrier(2), ctx.Queue(), ctx.Event()
    workers = [ctx.Process(target=_worker, args=(url, barrier, result, stop)) for _ in range(2)]
    try:
        for worker in workers:
            worker.start()
        assert {result.get(timeout=60), result.get(timeout=60)} == {"claimed", 409}
    finally:
        for worker in workers:
            if worker.is_alive():
                worker.kill()
            if worker.pid:
                worker.join(timeout=10)
        result.close()
    with Session(engine) as db:
        with pytest.raises(AppError) as conflict:
            _reserve_once(db)
        assert conflict.value.status_code == 409
    with Session(engine) as db:
        assert db.scalars(select(ToolReceipt)).one().run_id == "run_shared"
    engine.dispose()


def test_database_abort(tmp_path):
    engine = create_engine("sqlite:///" + (tmp_path / "abort.db").as_posix())
    ToolInvocation.__table__.create(engine)
    ToolReceipt.__table__.create(engine)
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TRIGGER abort_claim BEFORE UPDATE ON tool_invocations BEGIN SELECT no_such_function(); END"
        )
    with Session(engine) as db, pytest.raises(OperationalError, match="no_such_function"):
        _reserve_once(db)
    with engine.begin() as conn:
        conn.exec_driver_sql("DROP TRIGGER abort_claim")
    with Session(engine) as db:
        assert db.scalar(select(ToolReceipt)) is None
        assert db.scalar(select(ToolInvocation)) is None
        assert _reserve_once(db)[0] is not None
    engine.dispose()

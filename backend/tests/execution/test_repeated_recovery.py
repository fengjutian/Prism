import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy

import pytest

from app.core.errors import AppError
from app.db.session import SessionLocal
from app.models.entities import Run, RunEvent
from app.services.agents.recovery.task_recovery import MARK, recover, recoverable
from tests.fixtures.checkpoint_run import (
    capture_checkpoint,
    capture_timeout_checkpoint,
    install_recovery_provider,
    restore_running,
)
from tests.fixtures.crash_process import await_dead, await_ready, kill_now, start_child


@pytest.mark.parametrize("legacy", [True, False])
def test_stale_revision_cannot_replace_same_pid_and_turn(client, conversation, monkeypatch, legacy):
    run_id, _, _ = capture_timeout_checkpoint(client, conversation, monkeypatch)
    install_recovery_provider(monkeypatch)
    with SessionLocal() as db:
        row = db.get(Run, run_id)
        assert row.checkpoint[0][MARK]["revision"]
        if legacy:
            checkpoint = deepcopy(row.checkpoint)
            del checkpoint[0][MARK]["revision"]
            row.checkpoint = checkpoint
            db.commit()
    with SessionLocal() as db:
        stale = db.get(Run, run_id)
        assert recoverable(stale)
        with SessionLocal() as writer:
            current = writer.get(Run, run_id)
            updated = deepcopy(current.checkpoint)
            updated[0][MARK]["revision"] = "newer"
            current.checkpoint = updated
            writer.commit()
        with pytest.raises(AppError) as conflict:
            asyncio.run(recover(db, stale))
        assert conflict.value.status_code == 409
    with SessionLocal() as db:
        row = db.get(Run, run_id)
        assert row.checkpoint == updated
        assert not db.query(RunEvent).filter_by(run_id=run_id, type="run.recovered").count()


def test_legacy_checkpoint_recovers(client, conversation, monkeypatch):
    run_id, _, _ = capture_timeout_checkpoint(client, conversation, monkeypatch)
    install_recovery_provider(monkeypatch)
    with SessionLocal() as db:
        row = db.get(Run, run_id)
        checkpoint = deepcopy(row.checkpoint)
        del checkpoint[0][MARK]["revision"]
        row.checkpoint = checkpoint
        db.commit()
    response = client.post(f"/api/v1/conversations/{conversation['id']}/runs/{run_id}/recover")
    assert response.json() == {"state": "succeeded"}


def test_one_recovery_after_three_owner_crashes(client, conversation, monkeypatch):
    run_id, checkpoint, iteration = capture_checkpoint(client, conversation, monkeypatch)
    restore_running(run_id, checkpoint, iteration)
    install_recovery_provider(monkeypatch)

    for _ in range(3):
        with start_child({"run_id": run_id, "mode": "claim"}) as proc:
            try:
                pid = int(await_ready(proc)["pid"])
                kill_now(proc, pid)
            finally:
                if proc.poll() is None:
                    proc.kill()
        with SessionLocal() as db:
            row = db.get(Run, run_id)
            assert row.status == "running" and row.checkpoint_iteration == iteration
            owner = row.checkpoint[0][MARK]
            assert owner["pid"] == pid and await_dead(owner["host"], pid)
            assert row.checkpoint[1:] == checkpoint[1:]
            assert recoverable(row)

    workers = 8
    barrier = threading.Barrier(workers)

    def attempt():
        with SessionLocal() as db:
            row = db.get(Run, run_id)
            assert recoverable(row)
            barrier.wait(timeout=30)
            try:
                asyncio.run(recover(db, row))
            except AppError as exc:
                assert exc.status_code == 409
                return "conflict"
            return "recovered"

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(attempt) for _ in range(workers)]
        outcomes = [future.result(timeout=90) for future in futures]
    assert sorted(outcomes) == ["conflict"] * (workers - 1) + ["recovered"]
    with SessionLocal() as db:
        row = db.get(Run, run_id)
        assert row.status == "succeeded" and not recoverable(row)
        assert db.query(RunEvent).filter_by(run_id=run_id, type="run.recovered").count() == 1

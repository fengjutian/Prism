import asyncio
import json
import socket
from copy import deepcopy
from unittest.mock import Mock

import pytest

from app.core.request_context import principal_var
from app.core.security import WRITE_AGENTS, Principal
from app.db.session import SessionLocal
from app.models.entities import Agent, Run, ToolInvocation
from app.services.agents.recovery import compensation_queue as queue
from app.services.agents.recovery import file_compensation as files
from app.services.agents.recovery import unattended
from app.services.agents.recovery.task_recovery import MARK
from app.services.execution.runs import finalize_failure
from tests.execution.test_local_directory import folder as folder_fixture  # noqa: F401
from tests.execution.test_local_directory import local_directory_grant_key
from tests.fixtures.checkpoint_run import capture_timeout_checkpoint, install_recovery_provider


def test_isolation_receipt(client, conversation, monkeypatch, tmp_path):
    rid, _, _ = capture_timeout_checkpoint(client, conversation, monkeypatch)
    install_recovery_provider(monkeypatch)
    with SessionLocal() as db:
        run = db.get(Run, rid)
        cp = deepcopy(run.checkpoint)
        marker = cp[0][MARK]
        marker.update(host="retired", resume_as={"method": "api_key", "user_id": ""})
        run.checkpoint = cp
        run.status = "running"
        run.finished_at = run.error_code = None
        run.chat_controls = {"unattended": True}
        tenant = run.tenant_id
        owner = Principal(run.key_id, "owner", "admin", frozenset({WRITE_AGENTS}))
        db.commit()
        key = unattended._snapshot_key(run)
        monkeypatch.setenv("PRISM_ISOLATION_RECEIPTS", str(tmp_path))
        path = tmp_path / (marker["revision"] + ".json")
        receipt = {
            "run_id": rid,
            "host": "retired",
            "revision": marker["revision"],
            "tenant_id": tenant,
            "source_isolated": True,
        }
        assert unattended.isolated_boundary(run) is None
        for field in receipt:
            path.write_text(json.dumps({**receipt, field: "invalid"}))
            assert unattended.isolated_boundary(run) is None
        path.write_text(json.dumps(receipt))
        assert unattended.isolated_boundary(run) == ("retired", marker["revision"])
    monkeypatch.setattr(unattended, "restored_principal", lambda db, job: owner)
    asyncio.run(unattended.resume_one(tenant, rid, expected=key))
    with SessionLocal() as db:
        assert db.get(Run, rid).status == "succeeded"


@pytest.mark.parametrize("mode", ["success", "conflict", "exhausted", "wrong_host"])
def test_durable_retry(agent, folder_fixture, monkeypatch, mode):  # noqa: F811
    path = folder_fixture / "note.md"
    path.write_text("after")
    principal = Principal("owner", "owner", "admin", frozenset({WRITE_AGENTS}))
    with SessionLocal() as db:
        a = db.get(Agent, agent["id"])
        a.local_directory_access = "edit"
        a.local_directory_grant_key = local_directory_grant_key()
        row = Run(
            id="retry",
            key_id="owner",
            agent_id=a.id,
            status="running",
            chat_controls={"rollback_files_on_failure": True},
        )
        db.add(row)
        db.add(
            ToolInvocation(
                run_id=row.id,
                agent_id=a.id,
                tool_name="local_directory.modify",
                status="succeeded",
                file_checkpoint={
                    "grant_key": a.local_directory_grant_key,
                    "path": "note.md",
                    "before": "before",
                    "after": "after",
                },
            )
        )
        db.commit()
        token = principal_var.set(principal)
        try:
            finalize_failure(db, run_id=row.id, error_code="tool_error", error_message="test", fallback={})
        finally:
            principal_var.reset(token)
        assert row.chat_controls[queue.KEY]["host"] == socket.gethostname()
        with monkeypatch.context() as patch:
            patch.setattr(files, "modify_local_file", Mock(side_effect=OSError("busy")))
            files.compensate_failure(db, row.id, principal)
        assert row.chat_controls[queue.KEY]["state"] == "pending"
    if mode == "conflict":
        path.write_text("edited")
    if mode == "wrong_host":
        monkeypatch.setattr(queue.socket, "gethostname", lambda: "other")
    restore = Mock(return_value=None if mode == "exhausted" else principal)
    monkeypatch.setattr(queue, "restored_principal", restore)
    queue.retry_due()
    assert not restore.called
    for _ in range(4):
        with SessionLocal() as db:
            row = db.get(Run, "retry")
            row.chat_controls = {**row.chat_controls, queue.KEY: {**row.chat_controls[queue.KEY], "due": 0}}
            db.commit()
        queue.retry_due()
    with SessionLocal() as db:
        job = db.get(Run, "retry").chat_controls[queue.KEY]
        assert (
            job["state"]
            == {"success": "completed", "conflict": "blocked", "exhausted": "exhausted", "wrong_host": "pending"}[
                mode
            ]
        )
        assert job["attempt"] == {"success": 1, "conflict": 1, "exhausted": 3, "wrong_host": 0}[mode]
    assert path.read_text() == {"success": "before", "conflict": "edited"}.get(mode, "after")

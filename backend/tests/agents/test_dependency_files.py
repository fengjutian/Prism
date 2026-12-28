import asyncio
import hashlib
from unittest.mock import Mock

import pytest

from app.core.errors import AppError
from app.db.session import SessionLocal
from app.models.entities import Run, ToolArtifact
from app.services.agents.collaboration import dependency_files as files
from app.services.agents.collaboration import subagents
from app.services.agents.recovery import unattended


@pytest.mark.parametrize(
    "case",
    ["valid", "denied", "changed", "duplicate", "wrong_parent", "restricted", "oversize", "wrong_run", "failed"],
)
def test_real_file_handoff(agent, tmp_path, monkeypatch, case):
    data = b"7" if case != "oversize" else b"x" * (files.MAX_BYTES + 1)
    path = tmp_path / "report.csv"
    path.write_bytes(b"8" if case == "changed" else data)
    monkeypatch.setattr(files, "stored_path", lambda item: path)
    monkeypatch.setattr(files, "can_read_artifact", lambda db, item: case != "denied")
    with SessionLocal() as db:
        db.add(
            Run(
                id="source",
                agent_id=agent["id"],
                parent_run_id="parent",
                status="failed" if case == "failed" else "succeeded",
            )
        )
        item = ToolArtifact(
            run_id="source",
            invocation_id="call",
            agent_id=agent["id"],
            tool_name="export",
            path="output/report.csv",
            sha256=hashlib.sha256(data).hexdigest(),
            size_bytes=len(data),
            sensitivity="L2" if case == "restricted" else "L1",
        )
        db.add(item)
        db.flush()
        ref = {
            "artifact_id": item.id,
            "run_id": "other" if case == "wrong_run" else "source",
            "name": path.name,
            "sha256": item.sha256,
            "size": len(data),
        }
        inputs = [{"index": 0, "verified_outputs": [ref]}]
        if case == "duplicate":
            inputs.append({"index": 1, "verified_outputs": [ref]})
        coro = files.read_inputs(db, "other" if case == "wrong_parent" else "parent", inputs, [path.name])
        if case == "valid":
            assert asyncio.run(coro) == [{"index": 0, "artifact_id": item.id, "name": path.name, "content": "7"}]
        else:
            with pytest.raises(files.DependencyUnavailable):
                asyncio.run(coro)


@pytest.mark.parametrize("name", ["../a.md", "a.pdf", "input/a.csv", "a.txt"])
def test_invalid_inputs_block_dispatch(name):
    task = {
        "task": "summary",
        "agent_id": "b",
        "dependency_files": [name],
        "depends_on": [0] if name != "a.txt" else [],
    }
    with pytest.raises(AppError):
        asyncio.run(
            subagents.run_subagent_batch(
                Mock(), arguments={"tasks": [{"agent_id": "a", "task": "generate"}, task]}, parent_run_id="p"
            )
        )


def test_background_rechecks_owner_and_privacy(agent, monkeypatch):
    monkeypatch.setattr(unattended, "recoverable", lambda run: True)
    principal = Mock(return_value=None)
    monkeypatch.setattr(unattended, "restored_principal", principal)
    with SessionLocal() as db:
        run = Run(
            id="waiting",
            agent_id=agent["id"],
            chat_controls={"unattended": True},
            checkpoint_iteration=5,
            checkpoint=[
                {
                    unattended.MARK: {
                        "revision": "new",
                        "host": "node",
                        "pid": 99,
                        "resume_as": {"method": "key", "user_id": ""},
                    }
                }
            ],
        )
        db.add(run)
        db.commit()
        tenant = run.tenant_id
        key = unattended._snapshot_key(run)
        asyncio.run(unattended.resume_one(tenant, run.id, expected=(5, "old", "node", 99)))
        principal.assert_not_called()
        asyncio.run(unattended.resume_one(tenant, run.id, expected=key))
        principal.assert_called_once()
        run.chat_controls = {"unattended": True, "temporary": True}
        db.commit()
        asyncio.run(unattended.resume_one(tenant, run.id, expected=key))
        principal.assert_called_once()


@pytest.mark.parametrize("tampered", [False, True])
def test_batch_file_gate_precedes_consumer(agent, monkeypatch, tmp_path, tampered):
    path = tmp_path / "summary.txt"
    path.write_bytes(b"bad" if tampered else b"abc")
    monkeypatch.setattr(files, "stored_path", lambda item: path)
    invoked = []

    async def fake_child(db, *, arguments, parent_run_id):
        invoked.append(arguments["task"])
        if arguments["task"] == "producer":
            db.add(Run(id="producer-run", agent_id=agent["id"], parent_run_id=parent_run_id, status="succeeded"))
            item = ToolArtifact(
                run_id="producer-run",
                agent_id=agent["id"],
                invocation_id="call",
                tool_name="export",
                path=path.name,
                size_bytes=3,
                sha256=hashlib.sha256(b"abc").hexdigest(),
            )
            db.add(item)
            db.flush()
            return {
                "quality": {"accepted": True},
                "answer": "done",
                "verified_outputs": [
                    {
                        "name": path.name,
                        "sha256": item.sha256,
                        "size": 3,
                        "artifact_id": item.id,
                        "run_id": item.run_id,
                    }
                ],
            }
        return {"answer": arguments["_dependency_documents"][0]["content"], "quality": {"accepted": True}}

    monkeypatch.setattr(subagents, "run_subagent", fake_child)
    tasks = [{"agent_id": agent["id"], "task": name, "max_expert_runs": 1} for name in ["producer", "consumer"]]
    tasks[1].update(depends_on=[0], dependency_files=[path.name])
    with SessionLocal() as db:
        result = asyncio.run(subagents.run_subagent_batch(db, arguments={"tasks": tasks}, parent_run_id="batch"))
    consumer = result["results"][1]
    if tampered:
        assert consumer["error_code"] == "dependency_file_unavailable"
        assert invoked == ["producer"]
    else:
        assert consumer["result"]["answer"] == "abc"
        assert invoked == ["producer", "consumer"]
    assert "_dependency_documents" not in tasks[1]

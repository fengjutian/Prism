import asyncio
from copy import deepcopy
from decimal import Decimal
from hashlib import sha256
from types import SimpleNamespace

import pytest

from app.core.request_context import principal_var
from app.core.security import WRITE_AGENTS, Principal
from app.db.session import SessionLocal
from app.models.entities import Agent, Run, ToolArtifact, ToolInvocation
from app.services.agents.collaboration import dependency_files as files
from app.services.agents.planning import simulation
from app.services.agents.recovery.file_compensation import compensate_failure
from app.services.agents.recovery.task_recovery import MARK
from app.services.agents.runtime.run_finalization import fail_run
from app.services.usage_reporting.pricing import ModelPrice, PriceTable
from tests.execution.test_local_directory import folder as folder_fixture  # noqa: F401
from tests.execution.test_local_directory import local_directory_grant_key
from tests.fixtures.checkpoint_run import capture_timeout_checkpoint, install_recovery_provider


@pytest.mark.parametrize("priced", [True, False])
def test_simulation(client, agent, monkeypatch, priced):
    price = ModelPrice(Decimal(1), Decimal(2)) if priced else None
    monkeypatch.setattr(simulation, "current_price_table", lambda: PriceTable({}, price, "USD"))
    with SessionLocal() as db:
        count = db.query(Run).count()
    res = client.post(
        f"/api/v1/agents/{agent['id']}/simulate",
        json={
            "task": "summarize",
            "model_calls": 2,
            "tools": ["export"],
            "output_tokens_per_call": 20,
            "token_budget": 1,
            "cost_budget_micros": 1,
        },
    )
    assert res.status_code == 200, res.text
    plan = res.json()
    assert plan["completion_tokens"] == 40
    assert plan["estimated_cost_micros"] == (plan["prompt_tokens"] + 80 if priced else None)
    assert "token_budget" in plan["blockers"]
    assert ("cost_budget" if priced else "price_unknown") in plan["blockers"]
    with SessionLocal() as db:
        assert db.query(Run).count() == count


def test_takeover(client, conversation, monkeypatch):
    rid, _, _ = capture_timeout_checkpoint(client, conversation, monkeypatch)
    install_recovery_provider(monkeypatch)
    with SessionLocal() as db:
        row = db.get(Run, rid)
        cp = deepcopy(row.checkpoint)
        marker = cp[0][MARK]
        marker.update(host="retired-host", resume_as={"method": "api_key", "user_id": ""})
        row.checkpoint = cp
        row.status = "running"
        row.error_code = row.finished_at = None
        row.chat_controls = {"unattended": True}
        db.commit()
    path = f"/api/v1/conversations/{conversation['id']}/runs/{rid}/takeover"
    args = {"host": marker["host"], "revision": marker["revision"], "source_isolated": True}
    assert client.post(path, json=dict(args, source_isolated=False)).status_code == 403
    stale = client.post(path, json=dict(args, revision="old"))
    assert stale.status_code == 409, stale.text
    res = client.post(path, json=args)
    assert res.status_code == 200, res.text
    assert res.json()["state"] == "succeeded"
    assert client.post(path, json=args).status_code in (403, 409)


@pytest.mark.parametrize(
    "enabled,content,expected", [(False, "after", "after"), (True, "after", "before"), (True, "edited", "edited")]
)
def test_compensation(agent, folder_fixture, enabled, content, expected):  # noqa: F811
    target = folder_fixture / "note.md"
    target.write_text(content)
    principal = Principal("owner", "owner", "admin", frozenset({WRITE_AGENTS}))
    with SessionLocal() as db:
        a = db.get(Agent, agent["id"])
        a.local_directory_access = "edit"
        a.local_directory_grant_key = local_directory_grant_key()
        row = Run(
            id="failed-run",
            key_id="owner",
            agent_id=a.id,
            status="running",
            chat_controls={"rollback_files_on_failure": enabled},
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
            fail_run(db, SimpleNamespace(run=row, run_id=row.id, fallback={}), "tool_error", "test")
        finally:
            principal_var.reset(token)
        assert row.status == "failed"
        assert target.read_text() == expected
        if expected == "before":
            target.write_text("after")
            compensate_failure(db, row.id, principal)
            assert target.read_text() == "after"


def test_versions(agent, monkeypatch, tmp_path):
    monkeypatch.setattr(files, "stored_path", lambda item: tmp_path / item.run_id)
    monkeypatch.setattr(files, "can_read_artifact", lambda db, item: True)
    inputs = []
    name = "report.csv"
    with SessionLocal() as db:
        for index, value in enumerate(["first", "second"]):
            (tmp_path / value).write_text(value)
            db.add(Run(id=value, agent_id=agent["id"], parent_run_id="parent", status="succeeded"))
            item = ToolArtifact(
                run_id=value,
                invocation_id=value,
                agent_id=agent["id"],
                tool_name="export",
                path="output/" + name,
                sha256=sha256(value.encode()).hexdigest(),
                size_bytes=len(value),
                sensitivity="L1",
            )
            db.add(item)
            db.flush()
            inputs.append(
                {
                    "index": index,
                    "verified_outputs": [
                        {
                            "artifact_id": item.id,
                            "run_id": value,
                            "name": name,
                            "sha256": item.sha256,
                            "size": len(value),
                        }
                    ],
                }
            )
        catalog = files.version_catalog(
            [
                {"index": i["index"], "status": "succeeded", "result": dict(i, quality={"accepted": True})}
                for i in inputs
            ]
        )
        assert catalog[0]["conflict"]
        for pin in [None, {name: "0" * 64}]:
            with pytest.raises(files.DependencyUnavailable):
                asyncio.run(files.read_inputs(db, "parent", inputs, [name], pin))
        assert (
            asyncio.run(files.read_inputs(db, "parent", inputs, [name], {name: item.sha256}))[0]["content"]
            == "second"
        )

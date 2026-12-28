import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from app.core.config import settings
from app.core.errors import AppError
from app.db.session import SessionLocal
from app.models.entities import Agent, ToolInvocation
from app.services.agents.runtime.task_assist import retry_stream
from app.services.model_providers.model_gateway import ModelReply, StreamDone, TextDelta, ToolCall
from app.services.tooling.core.receipts import reserve
from app.services.tooling.workspace.local_directory import local_directory_grant_key


@pytest.mark.parametrize(
    "case", ["unchanged", "modified", "rewound", "revoked", "missing", "in_flight", "timeout"]
)
def test_receipt_replay(client, agent, tmp_path, monkeypatch, case):
    config = tmp_path / "grant.txt"
    config.write_text(str(tmp_path), encoding="utf-8")
    monkeypatch.setattr(settings, "local_directory_config_file", str(config))
    grant = local_directory_grant_key()
    target = tmp_path / "note.txt"
    target.write_text("after", encoding="utf-8")
    remote = case in {"in_flight", "timeout"}
    tool = SimpleNamespace(execution_type="mcp" if remote else "builtin", read_only=False)
    run_id = f"run_{uuid4().hex}"

    def request(db):
        row = ToolInvocation(
            run_id=run_id,
            agent_id=agent["id"],
            tool_name="remote.create" if remote else "local_directory.modify",
            arguments={"path": "note.txt", "text": "after"},
            status="denied",
        )
        db.add(row)
        db.flush()
        return row

    with SessionLocal() as db:
        owner = db.get(Agent, agent["id"])
        owner.local_directory_access = "edit"
        owner.local_directory_grant_key = grant
        first = request(db)
        receipt, prior = reserve(db, first, tool)
        assert receipt and not prior
        first_id = first.id
        if not remote:
            first.file_checkpoint = {
                "grant_key": grant,
                "path": "note.txt",
                "before": "before",
                "after": "after",
                "rewound": case == "rewound",
            }
            first.status = "succeeded"
        if case == "timeout":
            first.status = "failed"
            first.error_code = "timeout"
        if case == "revoked":
            owner.local_directory_grant_key = None
        db.commit()
    if case == "modified":
        target.write_text("external", encoding="utf-8")
    if case == "missing":
        target.unlink()
    with SessionLocal() as db:
        second = request(db)
        if case == "unchanged":
            receipt, prior = reserve(db, second, tool)
            assert receipt is None and prior.id == first_id
        else:
            with pytest.raises(AppError) as exc:
                reserve(db, second, tool)
            assert exc.value.status_code == 409
    if case == "modified":
        assert target.read_text(encoding="utf-8") == "external"


@pytest.mark.parametrize("case", ["eof", "disconnect", "no_resume", "unsafe_tool", "empty", "timeout"])
def test_model_interruption(monkeypatch, case):
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    attempts, prefixes, events = [], [], []

    async def source():
        attempts.append(1)
        if case == "timeout":
            raise TimeoutError
        if case == "empty":
            return
        yield TextDelta("alpha")
        if case == "disconnect":
            raise ConnectionError

    async def resume(prefix):
        prefixes.append(prefix)
        calls = (ToolCall(id="x", name="echo", arguments={}),) if case == "unsafe_tool" else ()
        yield StreamDone(reply=ModelReply(text="alpha beta", tool_calls=calls))

    async def consume():
        async for event in retry_stream(source, Mock(), 1, resume=None if case == "no_resume" else resume):
            events.append(event)

    if case in {"eof", "disconnect"}:
        asyncio.run(consume())
        assert prefixes == ["alpha"]
        assert "".join(e.text for e in events if isinstance(e, TextDelta)) == "alpha beta"
        assert events[-1].reply.text == "alpha beta"
    else:
        with pytest.raises(TimeoutError if case == "timeout" else AppError):
            asyncio.run(consume())
        assert not any(isinstance(e, StreamDone) for e in events)
    assert len(attempts) == (2 if case in {"timeout", "empty"} else 1)

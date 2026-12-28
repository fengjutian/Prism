import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.services.agents.runtime import run_preparation
from app.services.memory_store import memory


def test_recall_trace_separates_exclusion_limit_and_manual(monkeypatch):
    db = Mock()
    db.get.return_value = SimpleNamespace(
        tenant_id="tenant", memory_policy={"profile": "private", "suppressed_ids": ["s"]}
    )
    store = Mock()
    store.review_candidates.return_value = []
    store.recall.return_value = [
        SimpleNamespace(id=key, content="private", sensitivity="L1") for key in ("s", "a", "b")
    ]
    monkeypatch.setattr(memory, "LibraryStore", lambda *_: store)
    block = memory.retrieve_block(db, "query", agent_id="agent", limit=1)
    assert block.trace == {"candidates": 3, "excluded": 1, "limited": 1, "selected": 1, "manual": True}
    store.recall.side_effect = RuntimeError("private")
    assert memory.retrieve_block(db, "query", agent_id="agent", limit=1).trace == {"status": "error"}


@pytest.mark.parametrize("private,enabled,status", [(True, True, "private"), (False, False, "disabled")])
def test_skipped_memory_does_not_query(monkeypatch, private, enabled, status):
    retrieve = Mock()
    monkeypatch.setattr(run_preparation, "retrieve_block", retrieve)
    monkeypatch.setattr(run_preparation.settings, "memory_enabled", enabled)
    conversation = SimpleNamespace(chat_controls={"temporary": private})
    result = asyncio.run(run_preparation._apply_memory_context(Mock(), conversation, Mock(), "query"))
    assert result == ("", 0, None, {"status": status})
    retrieve.assert_not_called()


@pytest.mark.parametrize(
    "text,status",
    [("private", "included"), ("x" * 200000, "budget"), ("", "empty"), ("private", "blocked")],
    ids=["included", "budget", "empty", "blocked"],
)
def test_run_started_tracks_final_memory_placement(client, conversation, monkeypatch, text, status):
    monkeypatch.setattr(run_preparation.settings, "memory_enabled", True)
    monkeypatch.setattr(run_preparation, "retrieve_block", lambda *a, **kw: memory.MemoryBlock(text=text))
    original = run_preparation.guardrails.acheck_surface

    async def check(db, value, surface, **kwargs):
        if surface == "memory":
            return SimpleNamespace(blocked=status == "blocked", text=value)
        return await original(db, value, surface, **kwargs)

    monkeypatch.setattr(run_preparation.guardrails, "acheck_surface", check)
    response = client.post(f"/api/v1/conversations/{conversation['id']}/messages", json={"content": "你好"})
    assert response.status_code == 200, response.text
    events = client.get(f"/api/v1/runs/{response.json()['run_id']}/events").json()["items"]
    payload = next(e["payload"] for e in events if e["type"] == "run.started")
    assert payload["memory_trace"] == {"status": status}
    assert payload["context"]["memory_chars"] == (len(text) if status == "included" else 0)

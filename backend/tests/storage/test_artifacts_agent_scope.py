"""产物列表的 Agent 视角：产物表没有 agent 列，按 Run 反查。"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.core.tenancy import reset_tenant, set_tenant
from app.db.session import SessionLocal
from app.models.entities import Run, ToolArtifact


def at(hour: int, minute: int) -> datetime:
    """固定到某一天的 UTC 时间，避免「同一秒插入」带来的排序抖动。"""
    return datetime(2026, 12, 8, hour, minute, tzinfo=UTC)


@pytest.fixture
def db_session(client):
    token = set_tenant("default")
    try:
        with SessionLocal() as db:
            yield db
    finally:
        reset_tenant(token)


def _run(db, run_id: str, agent_id: str | None, conversation_id: str | None = None) -> None:
    db.add(
        Run(
            id=run_id,
            agent_id=agent_id,
            conversation_id=conversation_id,
            status="succeeded",
        )
    )


def _artifact(
    db,
    invocation: str,
    run_id: str,
    path: str,
    created_at: datetime | None = None,
) -> ToolArtifact:
    row = ToolArtifact(
        invocation_id=invocation,
        run_id=run_id,
        tool_name="browser.screenshot",
        path=path,
        size_bytes=3,
        sha256="0" * 64,
        created_at=created_at or at(0, 0),
    )
    db.add(row)
    return row


def test_docx_filename_filter_before_paging(client, db_session):
    _run(db_session, "docs", "writer")
    paths = ["A[1].DOCX", "b-a[1].docx", "a[1].pdf", "a[1]/other.docx"]
    for i, path in enumerate(paths):
        _artifact(db_session, f"inv-{i}", "docs", path, at(10, i))
    db_session.commit()
    result = client.get(
        "/api/v1/artifacts",
        params={"docx_only": True, "filename": "a[1]", "limit": 1, "offset": 1},
    )
    assert result.status_code == 200, result.text
    assert result.json()["total"] == 2
    assert [item["path"] for item in result.json()["items"]] == ["A[1].DOCX"]


def test_list_artifacts_filters_by_agent(client, db_session):
    _run(db_session, "run-a-1", "agent-a")
    _run(db_session, "run-a-2", "agent-a")
    _run(db_session, "run-b-1", "agent-b")
    # created_at 显式错开：列表按生成时间倒序，同一秒内插入的顺序不该被测试依赖。
    _artifact(db_session, "inv-a-1", "run-a-1", "screenshots/a1.png", at(21, 0))
    _artifact(db_session, "inv-a-2", "run-a-2", "screenshots/a2.png", at(22, 0))
    _artifact(db_session, "inv-b-1", "run-b-1", "screenshots/b1.png", at(23, 0))
    db_session.commit()

    scoped = client.get("/api/v1/artifacts", params={"agent_id": "agent-a"})
    assert scoped.status_code == 200, scoped.text
    body = scoped.json()
    assert body["total"] == 2
    # 跨会话：两次运行都在，且不含别的 Agent 的产物。
    assert [item["path"] for item in body["items"]] == ["screenshots/a2.png", "screenshots/a1.png"]

    everything = client.get("/api/v1/artifacts")
    assert everything.status_code == 200, everything.text
    assert everything.json()["total"] == 3


def test_list_artifacts_agent_scope_is_combined_with_conversation(client, db_session):
    _run(db_session, "run-a-1", "agent-a", conversation_id="conv-1")
    _run(db_session, "run-a-2", "agent-a", conversation_id="conv-2")
    _artifact(db_session, "inv-a-1", "run-a-1", "a1.png")
    _artifact(db_session, "inv-a-2", "run-a-2", "a2.png")
    db_session.commit()

    page = client.get(
        "/api/v1/artifacts",
        params={"agent_id": "agent-a", "conversation_id": "conv-2"},
    )
    assert page.status_code == 200, page.text
    assert [item["path"] for item in page.json()["items"]] == ["a2.png"]

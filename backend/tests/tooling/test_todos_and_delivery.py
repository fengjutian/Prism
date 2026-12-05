"""P1 工具：`write_todos` 与 `send_file_to_user`。

`write_todos` 没有落库（平台还没有会话级待办表），所以这里重点测**契约**：
状态归一、上限、hint 是否把「下一步做什么」说清楚。
`send_file_to_user` 重点测**越权**：只交付当前租户可读的产物。
"""

from __future__ import annotations

import pytest

from app.core.errors import AppError
from app.db.session import SessionLocal
from app.models.entities import Run, ToolArtifact, ToolInvocation, now_utc
from app.services.tooling.delivery import (
    DELIVER_TOOL,
    ensure_deliver_tool,
    run_deliver_tool,
)
from app.services.tooling.todos import (
    TODO_TOOL,
    ensure_todo_tool,
    run_write_todos,
)
from app.services.tooling.tool_offload import DEFAULT_ALLOWED_TOOLS


def test_todos_are_normalized_and_counted():
    result = run_write_todos(
        {
            "todos": [
                {"content": "探索原站", "status": "in_progress"},
                {"content": "实现首页", "status": "pending"},
                {"content": "写错的 Status", "status": "???"},
                {"content": "   "},
            ]
        }
    )

    assert [todo["content"] for todo in result["todos"]] == ["探索原站", "实现首页", "写错的 Status"]
    assert result["counts"] == {"pending": 2, "in_progress": 1, "completed": 0}
    assert "in_progress" in result["hint"]


def test_todos_warn_on_multiple_in_progress():
    result = run_write_todos(
        {
            "todos": [
                {"content": "A", "status": "in_progress"},
                {"content": "B", "status": "in_progress"},
            ]
        }
    )
    assert "收敛到一个" in result["hint"]


def test_todos_all_done_points_to_delivery():
    result = run_write_todos({"todos": [{"content": "A", "status": "completed"}]})
    assert "验证与交付" in result["hint"]


def test_todos_cap_merges_oversized_lists():
    todos = [{"content": f"任务 {index}", "status": "pending"} for index in range(25)]
    result = run_write_todos({"todos": todos})

    assert len(result["todos"]) == 20
    assert "合并" in result["hint"]


def test_todo_tool_registers_once(client):
    with SessionLocal() as db:
        assert ensure_todo_tool(db) == [TODO_TOOL]
        db.commit()
    with SessionLocal() as db:
        assert ensure_todo_tool(db) == []


def test_p1_tools_are_default_allowed():
    assert {TODO_TOOL, DELIVER_TOOL} <= DEFAULT_ALLOWED_TOOLS


def _seed_artifact(db, *, path: str = "out/chart.png") -> str:
    db.add(Run(id="run-deliver", status="succeeded"))
    db.add(
        ToolInvocation(
            id="inv-deliver",
            run_id="run-deliver",
            tool_name="test",
            arguments={},
            status="succeeded",
        )
    )
    artifact = ToolArtifact(
        invocation_id="inv-deliver",
        run_id="run-deliver",
        tool_name="test",
        path=path,
        size_bytes=2048,
        sha256="0" * 64,
        created_at=now_utc(),
    )
    db.add(artifact)
    db.flush()
    return artifact.id


def test_deliver_returns_download_link(client):
    with SessionLocal() as db:
        artifact_id = _seed_artifact(db)
        result = run_deliver_tool(db, {"artifact_id": artifact_id, "note": "首页截图"})
        db.commit()

    assert result["type"] == "image"
    assert result["filename"] == "chart.png"
    assert result["download_url"] == f"/api/v1/artifacts/{artifact_id}/download"
    assert result["note"] == "首页截图"
    assert "download_url" in result["hint"]


def test_deliver_rejects_unknown_artifact(client):
    with SessionLocal() as db, pytest.raises(AppError) as caught:
        run_deliver_tool(db, {"artifact_id": "missing"})

    assert caught.value.status_code == 404


def test_deliver_tool_registers_once(client):
    with SessionLocal() as db:
        assert ensure_deliver_tool(db) == [DELIVER_TOOL]
        db.commit()
    with SessionLocal() as db:
        assert ensure_deliver_tool(db) == []

"""P1 工具：`write_todos` 与 `send_file_to_user`。

这里重点验证 `write_todos` 的工具契约：状态归一、上限，以及下一步提示。
`send_file_to_user` 重点测**越权**：只交付当前租户可读的产物。
"""

from __future__ import annotations

import pytest

from app.core.config import settings
from app.core.errors import AppError
from app.core.tenancy import reset_tenant, set_tenant
from app.db.session import SessionLocal
from app.models.entities import Run, ToolArtifact, ToolInvocation, now_utc
from app.services.tooling.builtin.delivery import (
    DELIVER_TOOL,
    FILES_TOOL,
    ensure_deliver_tool,
    run_deliver_tool,
    run_files_tool,
)
from app.services.tooling.builtin.todos import (
    TODO_TOOL,
    ensure_todo_tool,
    run_write_todos,
)
from app.services.tooling.core.offload import DEFAULT_ALLOWED_TOOLS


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
    from sqlalchemy import select

    from app.models.entities import ToolDefinition

    with SessionLocal() as db:
        ensure_deliver_tool(db)
        db.commit()
    with SessionLocal() as db:
        # 第二次必须是空操作（尊重管理员对已有行的改动）
        assert ensure_deliver_tool(db) == []
        names = set(db.scalars(select(ToolDefinition.name)).all())
    assert {DELIVER_TOOL, FILES_TOOL} <= names


def _seed_conversation_artifact(db, conversation_id: str, *, path: str = "out/report.docx") -> str:
    run_id = "run-files"
    db.add(Run(id=run_id, status="succeeded", conversation_id=conversation_id))
    db.add(
        ToolInvocation(
            id="inv-files",
            run_id=run_id,
            tool_name="office.exec",
            arguments={},
            status="succeeded",
        )
    )
    artifact = ToolArtifact(
        invocation_id="inv-files",
        run_id=run_id,
        tool_name="office.exec",
        path=path,
        size_bytes=4096,
        sha256="0" * 64,
        created_at=now_utc(),
    )
    db.add(artifact)
    db.flush()
    return artifact.id


def test_empty_conversation_reports_desktop_artifact_directory_only_for_local_tenant(monkeypatch):
    monkeypatch.setattr(settings, "local_directory_config_file", "local-directory.txt")
    monkeypatch.setattr(settings, "storage_backend", "local")
    monkeypatch.setattr(settings, "artifact_dir", r"C:\.prism")
    with SessionLocal() as db:
        result = run_files_tool(db, {}, conversation_id="empty-conversation")
        assert result["count"] == 0
        assert result["scope"] == "conversation"
        assert result["default_artifact_directory"] == r"C:\.prism"
        token = set_tenant("other")
        try:
            assert "default_artifact_directory" not in run_files_tool(db, {}, conversation_id="other")
        finally:
            reset_tenant(token)
        monkeypatch.setattr(settings, "local_directory_config_file", "")
        assert "default_artifact_directory" not in run_files_tool(db, {}, conversation_id="empty")


def test_files_tool_lists_conversation_artifacts(client, agent):
    conversation = client.post(f"/api/v1/agents/{agent['id']}/conversations", json={}).json()

    with SessionLocal() as db:
        artifact_id = _seed_conversation_artifact(db, conversation["id"])
        result = run_files_tool(db, {}, conversation_id=conversation["id"])
        db.commit()

    assert result["count"] == 1
    item = result["artifacts"][0]
    assert item["artifact_id"] == artifact_id
    assert item["filename"] == "report.docx"
    assert item["download_url"] == f"/api/v1/artifacts/{artifact_id}/download"
    assert "send_file_to_user" in result["hint"]


def test_files_tool_stays_empty_for_other_conversations(client, agent):
    conversation = client.post(f"/api/v1/agents/{agent['id']}/conversations", json={}).json()
    other = client.post(f"/api/v1/agents/{agent['id']}/conversations", json={}).json()

    with SessionLocal() as db:
        _seed_conversation_artifact(db, conversation["id"])
        result = run_files_tool(db, {}, conversation_id=other["id"])
        db.commit()

    assert result["count"] == 0
    assert "不要凭记忆编 artifact_id" in result["hint"]


def test_files_tool_needs_a_conversation(client):
    with SessionLocal() as db:
        result = run_files_tool(db, {}, conversation_id=None)

    assert result["count"] == 0
    assert "没有会话" in result["hint"]

import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy import select

from app.core.errors import AppError
from app.db.session import SessionLocal
from app.models.entities import Conversation, Run
from app.services.agents.collaboration.subagents import _task_with_parent_context
from app.services.agents.runtime import run_preparation
from app.services.agents.runtime.requirements import check_task_requirements, delegated_request


@pytest.mark.parametrize("suffix", ["", "/stream"])
def test_preflight_before_run(client, conversation, suffix):
    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages{suffix}",
        json={"content": "请绘制请假审批流程，并交付可编辑的 Visio 文件。"},
    )
    assert "visio.create" in response.text, response.text
    assert "tool_not_found" in response.text
    assert "event: delta" not in response.text
    assert "event: tool.started" not in response.text


@pytest.mark.parametrize("text", ["如何创建 Word 文档", "不要生成 Excel 文件", "给我生成 PPT 的示例代码"])
def test_advice(text):
    check_task_requirements(text, set())


@pytest.mark.parametrize(
    ("access", "expected"),
    [(None, "未授权或授权已失效"), ("read", "工作目录为只读"), ("edit", "策略未放行")],
)
def test_visio_blocker(monkeypatch, access, expected):
    tool = SimpleNamespace(
        name="visio.create",
        enabled=True,
        execution_type="builtin",
        read_only=False,
        requires_approval=False,
        approval_flow_id=None,
    )
    db = Mock()
    db.scalar.return_value = tool
    agent = SimpleNamespace(id="a", tool_names=[])
    run = SimpleNamespace(chat_controls={})
    engine = Mock()
    engine._local_directory_access.return_value = access
    engine.evaluate_tool.return_value.allowed = False
    monkeypatch.setattr(run_preparation, "PolicyEngine", lambda db: engine)
    monkeypatch.setattr(run_preparation, "workspace_access", lambda db, run: None)
    with pytest.raises(AppError) as exc:
        check_task_requirements(
            "生成 Visio 文件", set(), diagnose=lambda name: run_preparation._document_blocker(db, agent, run, name)
        )
    assert expected in exc.value.message
    assert exc.value.details == {"missing_tools": ["visio.create"]}
    if access == "edit":
        assert "工作目录" not in exc.value.message


def test_combined_request():
    text = "联网搜索，生成 report.xlsx 和 slides.pptx，并运行测试"
    with pytest.raises(AppError) as exc:
        check_task_requirements(text, {"ppt.create"})
    assert set(exc.value.details["missing_tools"]) == {"web_search", "excel.create", "workspace.run_script"}
    check_task_requirements(text, {"browser.navigate", "shell.exec"})
    check_task_requirements("生成 Visio 文件", {"visio.create"})
    check_task_requirements("生成 Visio 文件", {"visio.create_flow"})
    check_task_requirements("生成 Visio 文件", {"visio.import_bpmn"})


def test_child_only_checks_assigned_task(conversation, agent):
    with SessionLocal() as db:
        session = db.get(Conversation, conversation["id"])
        parent = Run(id="parent", agent_id=agent["id"], conversation_id=session.id)
        db.add(parent)
        db.flush()
        session.chat_controls = {"task_scope": []}
        packet = _task_with_parent_context(db, parent, "生成 Word 文件")
        with pytest.raises(AppError) as exc:
            asyncio.run(
                run_preparation.prepare_run(db, session, packet, parent_run_id=parent.id, build_gateway=None)
            )
        assert exc.value.details == {"missing_tools": ["word.create"]}
        assert db.scalar(select(Run).where(Run.parent_run_id == parent.id)) is None
        review = _task_with_parent_context(db, parent, "校对标题", ["交付 Visio 文件"])
        assert delegated_request(review) == "校对标题"


def test_team_supervisor_preflight(client, agent, monkeypatch):
    member = client.post("/api/v1/agents", json={"name": "成员"}).json()
    team = client.post(
        "/api/v1/teams",
        json={
            "name": "文档团队",
            "supervisor_agent_id": agent["id"],
            "members": [{"agent_id": member["id"], "role": "编辑"}],
        },
    ).json()
    monkeypatch.setattr(run_preparation, "available_tool_specs", lambda *args, **kwargs: [])
    response = client.post(f"/api/v1/teams/{team['id']}/runs", json={"message": "生成报告.xlsx"})
    assert response.status_code == 409, response.text
    assert "excel.create" in response.text


def test_read_only_mode(client, conversation):
    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "生成报告.xlsx", "mode": "ask"},
    )
    assert "Craft" in response.text, response.text

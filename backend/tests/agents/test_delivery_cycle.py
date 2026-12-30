import zipfile
from types import SimpleNamespace
from unittest.mock import Mock

from app.core.config import settings
from app.core.tenancy import DEFAULT_TENANT
from app.db.session import SessionLocal
from app.models.entities import GoalPlan, Message, Run, RunEvent
from app.services.agents.delivery.artifact_checks import requested_files, valid_content
from app.services.agents.delivery.completion_gate import completion_state
from app.services.agents.delivery.delivery_checks import written_file
from app.services.agents.delivery.stage_acceptance import collect_evidence, decide
from app.services.agents.models import execution_policy
from app.services.agents.recovery.task_recovery import MARK


def test_format_structure(tmp_path):
    p = tmp_path / "artifact"
    for kind, bad, good in [
        ("json", "{", '{"a":1}'),
        ("csv", "a,b\n1", "a,b\n1,2"),
        ("html", "<html></html>", "<p>ok</p>"),
        ("md", " ", "# title"),
    ]:
        p.write_text(bad, encoding="utf8")
        assert not valid_content(p, "report." + kind)
        p.write_text(good, encoding="utf8")
        assert valid_content(p, "report." + kind)
    assert not valid_content(p, "a.pdf")
    for kind, root, tag, part in [
        ("docx", "word/document.xml", "document", None),
        ("xlsx", "xl/workbook.xml", "workbook", "xl/worksheets/sheet1.xml"),
        ("pptx", "ppt/presentation.xml", "presentation", "ppt/slides/slide1.xml"),
    ]:
        assert not valid_content(p, "a." + kind)
        with zipfile.ZipFile(p, "w") as z:
            z.writestr(root, f"<{tag}><t>report</t></{tag}>")
            if part:
                z.writestr(part, "<root><t>ok</t></root>")
        assert valid_content(p, "a." + kind)


def test_original_goal_requires_every_output():
    expected = requested_files("生成 a.json 和 b.csv；不要导出 c.pdf")
    assert expected == ["a.json", "b.csv"]
    data = {
        "expected_outputs": expected,
        "verified_outputs": {"a.json": "ref"},
        "failures": {},
        "restricted": False,
        "actionable": True,
        "result": "",
        "available_tools": ["local_directory.create"],
    }
    assert completion_state(data, 0)["remaining"] == 1
    data["verified_outputs"]["b.csv"] = "ref2"
    assert completion_state(data, 0)["status"] == "verified"


def test_workspace_write_counts_as_delivery_evidence():
    """普通 Agent 走 local_directory.create 交付文件：写入成功本身就是落盘证据。

    这条证据通道以前是空的——「X exists」永远缺证据，运行补跑几轮后被判成
    未交付，而文件其实就在工作区里。
    """
    data = {
        "expected_outputs": ["summary.json"],
        "verified_outputs": {},
        "failures": {},
        "restricted": False,
        "actionable": True,
        "result": "",
        "available_tools": ["local_directory.create"],
    }
    assert completion_state(data, 0)["remaining"] == 1

    call = SimpleNamespace(name="local_directory.create", id="c1", arguments={"path": "summary.json"})
    item = written_file(call, {"path": "summary.json", "bytes_written": 17})
    assert item is not None
    assert item["name"] == "summary.json"
    data["written_files"] = {"summary.json": item}
    state = completion_state(data, 0)
    assert state["status"] == "verified"
    assert state["acceptance_criteria"][0]["evidence"] == [{"call_id": "c1", "path": "summary.json"}]

    # 写了 0 字节不算交付：验收条件仍然缺证据。
    assert written_file(call, {"bytes_written": 0}) is None
    # 没有路径的写入工具产出的是托管产物，走另一条证据链，不在这里记。
    assert written_file(SimpleNamespace(name="workspace.managed_write", id="c2", arguments={}), {}) is None


def test_stage_acceptance_sees_workspace_written_file():
    ctx = SimpleNamespace(
        data={
            "delivery": {
                "written_files": {
                    "index.html": {"path": "out/index.html", "tool": "local_directory.create", "call_id": "c9"}
                }
            }
        }
    )
    evidence = collect_evidence(ctx, stage={})
    assert "index.html" in evidence["verified_paths"]
    assert (
        decide({"verdict": "pass", "covered": [1]}, criteria=["index.html exists"], evidence=evidence)["verdict"]
        == "pass"
    )


def test_complex_route_obeys_restrictions(monkeypatch):
    monkeypatch.setattr(settings, "auto_acceptance", True)
    monkeypatch.setattr(settings, "execution_model_routes", {DEFAULT_TENANT: {"base": {"complex": "advanced"}}})
    registry = Mock()
    registry.route_for.return_value = SimpleNamespace(match="advanced")
    monkeypatch.setattr(execution_policy, "get_registry", lambda: registry)
    state = SimpleNamespace(agent=SimpleNamespace(model="base"), recorder=Mock())
    d = {"goal": "开发网页，然后测试，最后交付"}
    assert execution_policy.select_model(state, d, "execution") == "advanced"
    assert execution_policy.select_model(state, {**d, "restricted": True}, "execution") == "base"
    registry.candidates.return_value = []
    assert execution_policy.select_model(state, d, "execution") == "base"


def test_replay_and_fork_are_detached(client, agent, conversation):
    cid = conversation["id"]
    plan = {
        "plan_id": "original",
        "goal": "original",
        "stages": [{"id": "s1", "status": "pending", "title": "one"}],
    }
    with SessionLocal() as db:
        msg = Message(conversation_id=cid, role="user", content="original")
        db.add(msg)
        db.flush()
        db.add(
            Run(
                id="cycle",
                agent_id=agent["id"],
                conversation_id=cid,
                checkpoint_iteration=1,
                checkpoint=[
                    {
                        "_checkpoint_user_message_id": msg.id,
                        MARK: {"revision": "r1", "goal_boundary": {"plan": plan}},
                    }
                ],
            )
        )
        for i in [1, 2]:
            db.add(
                RunEvent(run_id="cycle", seq=i, type="task.test", payload={"iteration": i, "arguments": "secret"})
            )
        db.commit()
    url = "/api/v1/runs/cycle"
    replay = client.get(url + "/replay?limit=1").json()
    assert replay["next_after"] == 1 and "secret" not in str(replay)
    assert client.get(url + "/replay?after=1").json()["frames"][0]["seq"] == 2
    assert client.post(url + "/checkpoint/branch?revision=old").status_code == 409
    response = client.post(url + "/checkpoint/branch?revision=r1")
    assert response.status_code == 201, response.text
    branch = response.json()
    assert branch["conversation_id"] != cid and branch["plan_id"] != "original"
    with SessionLocal() as db:
        copied = db.query(GoalPlan).filter_by(plan_id=branch["plan_id"]).one()
        assert copied.conversation_id == branch["conversation_id"]
        assert db.get(Run, "cycle").checkpoint[0][MARK]["revision"] == "r1"

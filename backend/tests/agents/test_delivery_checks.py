import json
from types import SimpleNamespace as Obj

import pytest

from app.core.config import settings
from app.db.session import SessionLocal
from app.services.agents.delivery import delivery_checks as checks
from app.services.agents.planning.work_handoff import evidence_notice, replica_gaps, unsupported
from app.services.model_providers.model_gateway import ModelReply, ToolCall
from app.services.tooling.workspace import actions
from app.services.tooling.workspace.local_directory import ensure_local_directory_tool
from tests.agents.test_agent_tool_loop import ScriptedProvider, _use
from tests.tooling.test_workspace_actions import project as project  # noqa: F401


@pytest.fixture
def replica():
    events = []
    state = Obj(
        run=Obj(chat_controls={}),
        user_message=Obj(content="复刻下面的网站，并在当前工作区交付一个可运行的新网站"),
        recorder=Obj(event=lambda name, **kw: events.append((name, kw))),
    )
    return state, Obj(data={}, turn=1), Obj(open_steps=0, outstanding=False, failed_checks=[]), events


def test_environment_facts_describe_available_tools(replica):
    state, ctx, work, _ = replica
    tips = checks.guidance(
        state,
        ctx,
        ["visio.create_flow", "visio.flow_read", "visio.flow_validate", "local_directory.create", "shell.exec"],
    )
    facts = next(tip for tip in tips if tip.startswith("环境事实"))
    assert "visio.create_flow" in facts
    assert "visio.flow_read" in facts
    assert "本地文件可写" in facts
    assert "可执行命令或脚本" in facts


def test_structured_gate_tracks_current_receipts_and_visual_difference(replica):
    state, ctx, work, events = replica
    names = ["local_directory.create", "workspace.smoke_test", "browser.compare_screenshots"]
    checks.guidance(state, ctx, names)
    d = ctx.data["delivery"]
    for name, result in zip(names, [{}, {"ok": True}, {"changed_ratio": 0.8}], strict=True):
        call = Obj(id="id-" + name, name=name, arguments={"private": "not_in_event"})
        checks.record(ctx, call, Obj(result=result), False, state.recorder)
    assert checks.complete_plan(ctx, state, work)
    gate = d["completion"]
    assert gate["status"] == "in_progress" and gate["remaining"] == 1
    assert [item["status"] for item in gate["acceptance_criteria"]] == ["verified", "verified", "pending"]
    receipt = gate["acceptance_criteria"][-1]["evidence"][0]
    assert receipt["call_id"] == "id-browser.compare_screenshots" and receipt["changed_ratio"] == 0.8
    assert "not_in_event" not in json.dumps(gate)
    assert unsupported("已完成复刻", d, work, ctx.data)
    checks.delivery_report(ctx, state, work)
    assert events[-1][1]["status"] == "incomplete"
    checks.record(ctx, Obj(name=names[0], id="rewrite"), Obj(result={}), False, state.recorder)
    assert "completion" not in d
    assert list(d["receipts"]) == ["files"]
    assert not checks.complete_plan(ctx, state, work)
    assert d["completion"]["blockers"] == ["no_progress"]


def test_smoke_does_not_prove_project_tests_and_receipts_survive_serialization(replica):
    state, ctx, work, events = replica
    state.user_message.content = "运行测试"
    checks.guidance(state, ctx, ["shell.exec", "workspace.smoke_test"])
    checks.record(ctx, Obj(name="workspace.smoke_test"), Obj(result={"ok": True}), False, state.recorder)
    assert checks.complete_plan(ctx, state, work)
    assert unsupported("已完成", ctx.data["delivery"], work, ctx.data)
    ctx.data["delivery"] = json.loads(json.dumps(ctx.data["delivery"]))
    call = Obj(name="shell.exec", id="run-test", arguments={"command": "pytest"})
    checks.record(ctx, call, Obj(result={"exit_code": 0}), False, state.recorder)
    assert not checks.complete_plan(ctx, state, work)
    checks.delivery_report(ctx, state, work)
    assert events[-1][1]["status"] == "verified"
    assert events[-1][1]["acceptance_criteria"][0]["evidence"][0]["call_id"] == "run-test"


@pytest.mark.parametrize("reason", ["authorization", "budget"])
def test_completion_blocker_cannot_be_bypassed_with_another_tool(replica, reason):
    state, ctx, work, _ = replica
    checks.guidance(state, ctx, ["local_directory.create", "local_directory.edit"])
    d = ctx.data["delivery"]
    d["failures"]["local_directory.edit"] = reason
    assert not checks.complete_plan(ctx, state, work)
    assert d["completion"]["blockers"] == [reason]
    assert not d["completion"]["steps"]


def test_build_and_tests_need_separate_evidence(replica):
    state, ctx, work, _ = replica
    state.user_message.content = "请运行构建并运行测试"
    checks.guidance(state, ctx, ["shell.exec"])
    d = ctx.data["delivery"]
    for command in ["echo pytest", "npm run build", "npm test"]:
        call = Obj(name="shell.exec", id="example", arguments={"command": command})
        checks.record(ctx, call, Obj(result={"exit_code": 0}), False, state.recorder)
        assert checks.complete_plan(ctx, state, work) == (command != "npm test")
        assert d["completion"]["remaining"] == {"echo pytest": 2, "npm run build": 1, "npm test": 0}[command]


def test_replica_corrects_once_and_invalidates_old_evidence(replica):
    state, ctx, work, events = replica
    names = ["local_directory.create", "workspace.smoke_test", "browser.compare_screenshots"]
    checks.guidance(state, ctx, names)
    d = ctx.data["delivery"]
    assert d["strict"] and checks.complete_plan(ctx, state, work)
    assert not checks.complete_plan(ctx, state, work)
    assert unsupported("已完成复刻", d, work, ctx.data)
    assert "缺少工具证据" in evidence_notice("已完成复刻", d, work, ctx.data)
    for name, result in zip(names, [{}, {"ok": True}, {"changed_ratio": 0.0}], strict=True):
        checks.record(ctx, Obj(name=name, arguments={}), Obj(result=result), False, state.recorder)
    assert not replica_gaps(d)
    assert not any("smoke_test" in tip for tip in checks.guidance(state, ctx, names))
    checks.record(ctx, Obj(name=names[0], arguments={}), Obj(result={}), False, state.recorder)
    assert len(replica_gaps(d)) == 2
    checks.delivery_report(ctx, state, work)
    assert "missing_replica_evidence" in events[-1][1]["reasons"]


@pytest.mark.parametrize("prefix", ["仅分析", "只给方案，", "不要执行，", "如何"])
def test_replica_preserves_analysis_scope(replica, prefix):
    state, ctx, work, _ = replica
    state.user_message.content = prefix + state.user_message.content
    checks.guidance(state, ctx, ["local_directory.create"])
    assert not ctx.data["delivery"]["replica"]
    assert not checks.complete_plan(ctx, state, work)


def test_replica_requires_actionable_tools_and_permission(replica):
    state, ctx, work, _ = replica
    checks.guidance(state, ctx, [])
    assert not checks.complete_plan(ctx, state, work)
    checks.guidance(state, ctx, ["local_directory.create"])
    ctx.data["delivery"]["failures"]["local_directory.edit"] = "authorization"
    assert not checks.complete_plan(ctx, state, work)


def test_replica_progress_and_repeated_write(replica):
    state, ctx, work, events = replica
    checks.guidance(state, ctx, ["local_directory.create", "workspace.smoke_test", "workspace.compare_layout"])
    assert checks.complete_plan(ctx, state, work)
    write = Obj(name="local_directory.create", arguments={})
    checks.record(ctx, write, Obj(result={}), False, state.recorder)
    assert checks.complete_plan(ctx, state, work)
    checks.record(ctx, write, Obj(result={}), False, state.recorder)
    assert not checks.complete_plan(ctx, state, work)
    assert events[-1][1]["reason"] == "no_progress"


def test_todo_progress_without_writes_is_bounded(replica):
    state, ctx, work, events = replica
    state.user_message.content = "整理项目资料"
    checks.guidance(state, ctx, ["local_directory.read"])
    for count in [4, 3, 2]:
        work.open_steps = count
        assert checks.complete_plan(ctx, state, work)
    work.open_steps = 1
    assert not checks.complete_plan(ctx, state, work)
    assert events[-1][1]["reason"] == "limit"


@pytest.mark.parametrize("text", ["如何运行测试", "不要跑测试", "不用运行测试", "explain how to run tests"])
def test_no_test_request_for_instructions_or_negation(replica, text):
    state, ctx, work, _ = replica
    state.user_message.content = text
    checks.guidance(state, ctx, ["shell.exec"])
    assert not ctx.data["delivery"]["requested"]
    assert not checks.complete_plan(ctx, state, work)


def test_test_only_goal_uses_deferred_tool_and_stops_after_success(replica):
    state, ctx, work, _ = replica
    checks.guidance(state, ctx, [])
    d = ctx.data["delivery"]
    d["goal"] = "请运行测试"
    checks.guidance(state, ctx, [])
    assert not d["replica"] and not checks.complete_plan(ctx, state, work)
    state.deferred_specs = [{"function": {"name": "shell.exec"}}]
    checks.guidance(state, ctx, [])
    assert checks.complete_plan(ctx, state, work)
    call = Obj(name="shell.exec", arguments={"command": "pytest"})
    checks.record(ctx, call, Obj(result={"exit_code": 0}), False, state.recorder)
    assert d["test_evidence"] and not checks.complete_plan(ctx, state, work)


def test_missing_step_and_permission_block():
    events = []
    recorder = Obj(event=lambda name, **kwargs: events.append((name, kwargs)))
    state = Obj(run=Obj(chat_controls={}), user_message=Obj(content="开发并运行测试"), recorder=recorder)
    ctx = Obj(data={"strategy": {"local_directory.edit": True}}, turn=2)
    work = Obj(open_steps=0, outstanding=False)
    checks.initialize(state, ctx, ["shell.exec"])
    checks.record(ctx, Obj(name="local_directory.edit"), Obj(result={}), False, recorder)
    ctx.data["validation_passed"] = True
    assert checks.complete_plan(ctx, state, work)
    assert not checks.complete_plan(ctx, state, work)
    checks.delivery_report(ctx, state, work)
    assert "missing_test_evidence" in events[-1][1]["reasons"]
    ctx.data["replan"] = "local_directory.read"
    ctx.data["delivery"]["failures"]["local_directory.read"] = "authorization"
    checks.guidance(state, ctx, ["local_directory.read_many"])
    assert events[-1][1]["alternatives"] == []
    ctx.data["delivery"]["failures"]["local_directory.read"] = "transient"
    checks.guidance(state, ctx, ["local_directory.read_many"])
    assert events[-1][1]["alternatives"] == ["local_directory.read_many"]


def test_managed_repair():
    ctx = Obj(data={}, turn=1)
    recorder = Obj(event=lambda *a, **k: None)
    state = Obj(run=Obj(chat_controls={}), user_message=Obj(content="运行测试"), recorder=recorder)
    checks.initialize(state, ctx, [checks.MANAGED])
    original = ToolCall(
        id="initial", name=checks.MANAGED, arguments={"script": "test", "files": ["package.json", "a.js"]}
    )
    checks.record(ctx, original, Obj(result={"exit_code": 1}, error_code=None), True, recorder)
    assert checks.needs_repair(ctx)
    checks.record(ctx, Obj(name="workspace.managed_edit"), Obj(result={}), False, recorder)
    retry = checks.next_check(ctx, [checks.MANAGED])
    assert retry.name == checks.MANAGED and retry.arguments == original.arguments
    checks.record(ctx, retry, Obj(result={"exit_code": 0}), False, recorder)
    assert ctx.data["delivery"]["result"] == "passed"
    assert not checks.needs_repair(ctx)
    assert checks.next_check(ctx, [checks.MANAGED]) is None


def test_autocheck_limits_and_authorization():
    ctx = Obj(data={}, turn=1)
    recorder = Obj(event=lambda *a, **k: None)
    state = Obj(
        run=Obj(chat_controls={"test_script": "test", "test_files": ["package.json"]}),
        user_message=Obj(content="开发"),
        recorder=recorder,
    )
    checks.initialize(state, ctx, [checks.SCRIPT])
    for i in range(3):
        checks.record(ctx, Obj(name="local_directory.create"), Obj(result={}), False, recorder)
        call = checks.next_check(ctx, [checks.SCRIPT])
        assert call and call.arguments["script"] == "test"
        checks.record(ctx, call, Obj(result={"exit_code": 1}, error_code=None), True, recorder)
        assert checks.needs_repair(ctx) is (i < 2)
        assert not checks.needs_repair(ctx)
    checks.record(ctx, Obj(name="local_directory.edit"), Obj(result={}), False, recorder)
    assert checks.next_check(ctx, [checks.SCRIPT]) is None
    assert checks.diagnosis("policy_denied") == "authorization"


@pytest.mark.parametrize("broken", [False, True])
def test_autocheck_gateway(client, agent, monkeypatch, project, broken):  # noqa: F811
    monkeypatch.setattr(settings, "executor_enabled", True)
    monkeypatch.setattr(settings, "executor_sandbox_backend", "docker")
    monkeypatch.setattr(settings, "executor_network_mode", "none")
    root, _ = project
    (root / "package.json").write_text('{"scripts":{"test":"node test.js"}}')
    with SessionLocal() as db:
        ensure_local_directory_tool(db)
        db.commit()
    url = f"/api/v1/agents/{agent['id']}"
    assert client.patch(url, json={"local_directory_access": "edit"}).is_success
    invoke = url + "/tools/workspace.run_script/invoke"
    args = {"arguments": {"files": ["package.json"], "script": "test"}}
    assert client.post(invoke, json=args).json()["status"] == "denied"
    assert client.post(
        "/api/v1/policy-rules",
        json={"agent_id": agent["id"], "tool_name": checks.SCRIPT, "effect": "allow", "priority": 100},
    ).is_success
    assert client.patch(url, json={"local_directory_access": "edit"}).is_success
    monkeypatch.setattr(settings, "executor_enabled", False)
    assert client.post(invoke, json=args).json()["status"] == "denied"
    monkeypatch.setattr(settings, "executor_enabled", True)
    cid = client.post(url + "/conversations", json={"title": "project", "mode": "craft"}).json()["id"]
    path = "/api/v1/conversations/" + cid
    assert (
        client.put(
            path + "/controls", json={"test_script": "test", "test_files": ["../secret", "package.json"]}
        ).status_code
        == 422
    )
    assert client.put(
        path + "/controls", json={"test_script": "test", "test_files": ["test.js", "package.json"]}
    ).is_success
    seen = []

    async def run(self, **kw):
        assert kw["require_offline"]
        seen.append((kw["workspace_dir"] / "project/test.js").read_text())
        return Obj(status="succeeded", stdout="ok", stderr="", exit_code=int(seen[-1] == "bad"))

    monkeypatch.setattr(actions.ExecutorClient, "run", run)
    provider = ScriptedProvider(
        [
            ModelReply(
                tool_calls=(
                    ToolCall(
                        id="write",
                        name="local_directory.create",
                        arguments={"path": "test.js", "text": "bad" if broken else "ok"},
                    ),
                )
            ),
            ModelReply(text="finished"),
            *(
                [
                    ModelReply(text="review"),
                    ModelReply(
                        tool_calls=(
                            ToolCall(
                                id="repair",
                                name="local_directory.edit",
                                arguments={"path": "test.js", "old": "bad", "new": "ok"},
                            ),
                        )
                    ),
                    ModelReply(text="fixed"),
                ]
                if broken
                else []
            ),
            ModelReply(text="tested"),
        ]
    )
    _use(monkeypatch, provider)
    response = client.post(path + "/messages", json={"content": "开发 test.js 并运行测试"})
    assert response.is_success, response.text
    assert seen == (["bad", "ok"] if broken else ["ok"])
    run_id = client.get("/api/v1/runs", params={"conversation_id": cid}).json()["items"][0]["id"]
    events = client.get("/api/v1/runs/" + run_id + "/events?limit=200").json()["items"]
    if broken:
        assert any(event["type"] == "task.repair" for event in events)
    assert next(event["payload"]["status"] for event in events if event["type"] == "task.delivery") == "verified"
    assert {"task.preflight", "task.project_check", "task.delivery"} <= {event["type"] for event in events}
    assert client.get("/api/v1/runs/" + run_id + "/resources").json()["calls"] >= 2

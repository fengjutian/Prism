"""多 Agent 协作：团队 CRUD、成员清单注入、派发边界（V0.4）。

核心不变量：

1. **团队不改 Agent 配置**：成员改提示词，下次派发立即生效；
2. **成员清单进系统提示词**：协调者要知道「谁擅长什么」；
3. **派发边界在网关强制**：提示词只是建议，模型生成的任意 agent_id 都要被拦。
"""

from __future__ import annotations

import asyncio
import threading
import time
from types import SimpleNamespace

import pytest

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.entities import TeamJob
from app.services.agents.collaboration import team_jobs
from app.services.agents.collaboration.subagents import ensure_spawn_tool
from app.services.agents.runtime import agent_runtime as agent_runtime_module
from app.services.execution.executor_client import ExecutorArtifact
from app.services.model_providers.model_gateway import ModelReply, StreamDone, TextDelta, ToolCall
from app.services.tooling.workspace import actions, managed
from app.services.tooling.workspace.managed import DELIVER, EDIT, READ, SEARCH, WRITE, ensure_managed_tools

SPAWN_SCHEMA = {
    "type": "object",
    "properties": {
        "agent_id": {"type": "string"},
        "task": {"type": "string"},
    },
    "required": ["agent_id", "task"],
    "additionalProperties": False,
}


class ScriptedProvider:
    def __init__(self, replies: list[ModelReply]) -> None:
        self._replies = list(replies)
        self.calls: list[list[dict]] = []

    async def generate(self, *, model, messages, tools=None):
        self.calls.append(list(messages))
        if not self._replies:
            return ModelReply(text="（脚本用完了）")
        return self._replies.pop(0)

    async def stream(self, *, model, messages, tools=None):
        yield StreamDone(reply=await self.generate(model=model, messages=messages, tools=tools))


def _use(monkeypatch, provider) -> None:
    monkeypatch.setattr(agent_runtime_module, "get_model_provider", lambda: provider)


def _agent(client, name: str) -> dict:
    response = client.post("/api/v1/agents", json={"name": name, "model": "gpt-4o-mini"})
    assert response.status_code == 201, response.text
    return response.json()


def _members(*pairs: tuple[dict, str]) -> list[dict]:
    return [
        {"agent_id": agent["id"], "role": role, "description": f"{agent['name']} 的说明"} for agent, role in pairs
    ]


def _team(client, supervisor: dict, members: list[dict], name: str = "交付团队"):
    return client.post(
        "/api/v1/teams",
        json={
            "name": name,
            "description": "负责把需求拆开",
            "supervisor_agent_id": supervisor["id"],
            "members": members,
        },
    )


def _register_spawn_tool(client) -> None:
    response = client.post(
        "/api/v1/tools",
        json={
            "name": "spawn_subagent",
            "description": "把子任务交给团队成员",
            "input_schema": SPAWN_SCHEMA,
        },
    )
    # 平台已按租户播种这个工具，重复注册是 409——这里只保证它存在。
    assert response.status_code in (201, 409), response.text


def _allow_spawn(client, agent_id: str) -> None:
    response = client.post(
        "/api/v1/policy-rules",
        json={"agent_id": agent_id, "tool_name": "spawn_subagent", "effect": "allow"},
    )
    assert response.status_code == 201, response.text


def _delegate(agent_id: str, task: str = "写一首诗", call_id: str = "call_1") -> ModelReply:
    return ModelReply(
        text="",
        tool_calls=(ToolCall(id=call_id, name="spawn_subagent", arguments={"agent_id": agent_id, "task": task}),),
    )


# ---------------------------------------------------------------------------
# CRUD
# ---------------------------------------------------------------------------


def test_create_and_read_a_team(client, agent):
    writer = _agent(client, "写手")
    reviewer = _agent(client, "审稿")

    response = _team(client, agent, _members((writer, "写"), (reviewer, "审")))
    assert response.status_code == 201, response.text
    body = response.json()

    assert body["supervisor_name"] == agent["name"]
    assert [item["name"] for item in body["members"]] == ["写手", "审稿"]
    assert body["members"][0]["role"] == "写"

    listed = client.get("/api/v1/teams").json()
    assert [item["id"] for item in listed] == [body["id"]]


def test_team_name_is_unique_per_tenant(client, agent):
    writer = _agent(client, "写手")
    assert _team(client, agent, _members((writer, "写"))).status_code == 201
    duplicate = _team(client, agent, _members((writer, "写")), name="交付团队")
    assert duplicate.status_code == 409


def test_validation_rejects_bad_members(client, agent):
    writer = _agent(client, "写手")

    # 协调者不能同时是成员
    assert _team(client, agent, _members((agent, "写"))).status_code == 422
    # 成员不能重复
    duplicate = _members((writer, "写")) * 2
    assert _team(client, agent, duplicate).status_code == 422
    # 成员必须真实存在
    missing = [{"agent_id": "no-such-agent", "role": "", "description": ""}]
    assert _team(client, agent, missing).status_code == 422
    # 空成员被 schema 拦住
    assert _team(client, agent, []).status_code == 422


def test_update_replaces_members(client, agent):
    writer = _agent(client, "写手")
    reviewer = _agent(client, "审稿")
    team = _team(client, agent, _members((writer, "写"))).json()

    response = client.patch(
        f"/api/v1/teams/{team['id']}",
        json={"name": "新名字", "members": _members((reviewer, "审"))},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["name"] == "新名字"
    assert [item["name"] for item in body["members"]] == ["审稿"]


def test_delete_team_keeps_conversations_but_unbinds_them(client, agent, monkeypatch):
    _use(monkeypatch, ScriptedProvider([ModelReply(text="好的")]))
    writer = _agent(client, "写手")
    team = _team(client, agent, _members((writer, "写"))).json()

    run = client.post(f"/api/v1/teams/{team['id']}/runs", json={"message": "开始"}).json()
    conversation_id = run["user_message"]["conversation_id"]

    assert client.delete(f"/api/v1/teams/{team['id']}").status_code == 204
    assert client.get(f"/api/v1/teams/{team['id']}").status_code == 404

    conversation = client.get(f"/api/v1/conversations/{conversation_id}").json()
    assert conversation["team_id"] is None


def test_team_is_tenant_scoped(client, agent, tenant_key):
    writer = _agent(client, "写手")
    team = _team(client, agent, _members((writer, "写"))).json()
    other = tenant_key("tenant-b")
    response = client.get(f"/api/v1/teams/{team['id']}", headers={"Authorization": f"Bearer {other}"})
    assert response.status_code == 404


# ---------------------------------------------------------------------------
# 运行时
# ---------------------------------------------------------------------------


def test_team_run_injects_member_list_into_system_prompt(client, agent, monkeypatch):
    provider = ScriptedProvider([ModelReply(text="分工完成")])
    _use(monkeypatch, provider)
    writer = _agent(client, "写手")
    reviewer = _agent(client, "审稿")
    team = _team(client, agent, _members((writer, "写"), (reviewer, "审"))).json()

    response = client.post(f"/api/v1/teams/{team['id']}/runs", json={"message": "写一篇"})
    assert response.status_code == 200, response.text

    system = provider.calls[0][0]["content"]
    assert "写手" in system and "审稿" in system
    assert writer["id"] in system
    assert "spawn_subagent" in system
    assert "spawn_subagents" in system

    conversation_id = response.json()["user_message"]["conversation_id"]
    assert client.get(f"/api/v1/conversations/{conversation_id}").json()["team_id"] == team["id"]


def test_team_run_records_team_id_on_run_started(client, agent, monkeypatch):
    _use(monkeypatch, ScriptedProvider([ModelReply(text="ok")]))
    writer = _agent(client, "写手")
    team = _team(client, agent, _members((writer, "写"))).json()

    run = client.post(f"/api/v1/teams/{team['id']}/runs", json={"message": "hi"}).json()
    events = client.get(f"/api/v1/runs/{run['run_id']}/events").json()["items"]
    started = next(item for item in events if item["type"] == "run.started")
    assert started["payload"]["team_id"] == team["id"]


def test_async_team(client, agent, monkeypatch):
    release = threading.Event()

    class LiveProvider(ScriptedProvider):
        async def stream(self, *, model, messages, tools=None):
            reply = await self.generate(model=model, messages=messages, tools=tools)
            if reply.text == "成员正文":
                yield TextDelta(text="成员")
                for _ in range(500):
                    if release.is_set():
                        break
                    await asyncio.sleep(0.02)
                yield TextDelta(text="正文")
            yield StreamDone(reply=reply)

    writer = _agent(client, "后台作者")
    team = _team(client, agent, _members((writer, "撰写"))).json()
    base = f"/api/v1/teams/{team['id']}"
    _register_spawn_tool(client)
    _allow_spawn(client, agent["id"])
    provider = LiveProvider([_delegate(writer["id"]), ModelReply(text="成员正文"), ModelReply(text="已汇总")])
    _use(monkeypatch, provider)
    prefs = {"workspace": "managed", "memory": "采用短句"}
    assert client.put(base + "/preferences", json=prefs).status_code == 200
    assert client.get(base + "/preferences").json()["memory"] == "采用短句"
    session = client.post(base + "/sessions").json()["id"]
    path = base + "/sessions/" + session
    response = client.post(path + "/dispatch", json={"message": "团队写作"})
    assert response.status_code == 202, response.text
    try:
        for _ in range(100):
            live = client.get(path).json()
            if live["members"] and live["members"][0]["answer"]:
                break
            time.sleep(0.05)
        assert live["members"][0]["answer"] == "成员"
        assert live["status"] == "running"
        assert client.post(path + "/dispatch", json={"message": "重复任务"}).status_code == 409
    finally:
        release.set()
    for _ in range(100):
        board = client.get(path).json()
        if board["status"] != "running":
            break
        time.sleep(0.05)
    assert board["status"] == "succeeded", board
    assert board["id"] == response.json()["run_id"]
    assert board["prompt"] == "团队写作"
    assert board["members"][0]["answer"] == "成员正文"
    assert board["answer"] == "已汇总"
    events = client.get(f"/api/v1/runs/{board['id']}/events").json()["items"]
    assert any(e["type"] == "team.callback" for e in events)
    assert len(provider.calls) == 3 and all("采用短句" in str(call[0]) for call in provider.calls)
    assert "成员正文" in str(provider.calls[-1])
    stream = client.get(path + "/events")
    assert stream.headers["content-type"].startswith("text/event-stream")
    assert "event: board" in stream.text and "成员正文" in stream.text
    review = client.post(path + "/review", json={"run_id": board["id"], "accept": True, "note": "保持短句"})
    assert review.json()["memory_saved"]
    memory = client.get(base + "/preferences").json()["memory"]
    assert "采用短句" in memory and "保持短句" in memory and "成员正文" not in memory
    other = _team(client, agent, _members((writer, "撰写")), "独立团队").json()
    assert not client.get(f"/api/v1/teams/{other['id']}/preferences").json()["memory"]
    assert not client.put(base + "/preferences", json={"memory": ""}).json()["memory"]


def test_changed_call_id(client, agent, monkeypatch):
    writer = _agent(client, "只派一次")
    team = _team(client, agent, _members((writer, "写"))).json()
    _register_spawn_tool(client)
    _allow_spawn(client, agent["id"])
    provider = ScriptedProvider(
        [
            _delegate(writer["id"]),
            ModelReply(text="作品"),
            _delegate(writer["id"], call_id="changed"),
            ModelReply(text="收尾"),
        ]
    )
    _use(monkeypatch, provider)
    base = f"/api/v1/teams/{team['id']}"
    sid = client.post(base + "/sessions").json()["id"]
    result = client.post(base + "/runs", json={"conversation_id": sid, "message": "开始"})
    assert result.status_code == 200, result.text
    board = client.get(base + "/sessions/" + sid).json()
    assert len(board["members"]) == 1
    assert board["answer"] == "收尾"
    assert "作品" in str(provider.calls[-1][-1])


def test_queue_resume(client, agent, monkeypatch):
    writer = _agent(client, "后台成员")
    team = _team(client, agent, _members((writer, "写"))).json()
    base = f"/api/v1/teams/{team['id']}/sessions"
    provider = ScriptedProvider([ModelReply(text="第一轮"), ModelReply(text="恢复成功")])
    _use(monkeypatch, provider)
    sid = client.post(base).json()["id"]
    path = base + "/" + sid
    assert client.post(path + "/dispatch", json={"message": "测试"}).status_code == 202
    for _ in range(100):
        if sid not in team_jobs.jobs:
            break
        time.sleep(0.02)
    with SessionLocal() as db:
        row = db.get(TeamJob, sid)
        assert row.status == "succeeded"
        row.run_id = "run_queue_test"
        row.status = "queued"
        row.pid = 9876543
        row.message = "第二轮"
        db.commit()
    monkeypatch.setattr(team_jobs, "dead_worker", lambda host, pid: pid == 9876543)

    async def restart():
        await team_jobs.resume_jobs()
        await asyncio.gather(*team_jobs.jobs.values())
        await team_jobs.resume_jobs()
        assert not team_jobs.jobs

    asyncio.run(restart())
    board = client.get(path).json()
    assert board["answer"] == "恢复成功", board
    assert len(provider.calls) == 2


def test_delegation_to_a_member_runs_the_child(client, agent, monkeypatch):
    writer = _agent(client, "写手")
    provider = ScriptedProvider(
        [
            _delegate(writer["id"]),
            ModelReply(text="诗写好了"),  # 子运行（写手）
            ModelReply(text="已完成"),  # 主运行收尾
        ]
    )
    _use(monkeypatch, provider)
    team = _team(client, agent, _members((writer, "写"))).json()
    _register_spawn_tool(client)
    _allow_spawn(client, agent["id"])

    response = client.post(f"/api/v1/teams/{team['id']}/runs", json={"message": "写诗"})
    assert response.status_code == 200, response.text

    run_id = response.json()["run_id"]
    invocations = client.get(
        "/api/v1/tool-invocations", params={"run_id": run_id, "tool_name": "spawn_subagent"}
    ).json()
    record = invocations["items"][0]
    assert record["status"] == "succeeded"
    assert record["result"]["agent_id"] == writer["id"]
    session = response.json()["user_message"]["conversation_id"]
    url = f"/api/v1/teams/{team['id']}/sessions/{session}"
    board = client.get(url)
    assert board.status_code == 200, board.text
    assert board.json()["members"][0]["answer"] == "诗写好了"
    assert board.json()["answer"] == "已完成"
    assert client.get(f"/api/v1/teams/{team['id']}/sessions").json()[0]["id"] == session
    assert client.post(url + "/review", json={"run_id": "stale", "accept": True}).status_code == 409
    assert client.post(url + "/review", json={"run_id": run_id, "accept": False}).status_code == 422
    assert client.post(url + "/review", json={"run_id": run_id, "accept": True}).status_code == 200
    assert client.get(url).json()["review"]["accept"]
    other = _team(client, agent, _members((writer, "写")), name="其他团队").json()
    assert client.get(f"/api/v1/teams/{other['id']}/sessions/{session}").status_code == 404


@pytest.mark.parametrize(("desktop", "docker"), [(False, False), (False, True), (True, False)])
def test_managed_team_delivery(client, agent, monkeypatch, tmp_path, desktop, docker):
    monkeypatch.setattr(settings, "artifact_dir", str(tmp_path))
    monkeypatch.setattr(settings, "workspace_storage_backend", "local")
    monkeypatch.setattr(settings, "workspace_database_url", "")
    with SessionLocal() as db:
        ensure_managed_tools(db)
        db.commit()
    writer = _agent(client, "撰稿人")
    team = _team(client, agent, _members((writer, "写作"))).json()
    base = f"/api/v1/teams/{team['id']}"
    if desktop:
        root = tmp_path / "shared"
        root.mkdir()
        config = tmp_path / "directory.txt"
        config.write_text(str(root), encoding="utf8")
        monkeypatch.setattr(settings, "local_directory_config_file", str(config))
        assert client.post(base + "/sessions?desktop=true").status_code == 403
        for owner in [agent, writer]:
            grant = client.patch("/api/v1/agents/" + owner["id"], json={"local_directory_access": "edit"})
            assert grant.status_code == 200, grant.text
    _register_spawn_tool(client)
    _allow_spawn(client, agent["id"])
    for name, owner in [(READ, agent), (WRITE, writer), (SEARCH, agent), (EDIT, agent), (DELIVER, agent)]:
        assert (
            client.post(
                "/api/v1/policy-rules",
                json={
                    "agent_id": owner["id"],
                    "tool_name": name,
                    "effect": "allow",
                },
            ).status_code
            == 201
        )
    provider = ScriptedProvider(
        [
            _delegate(writer["id"]),
            ModelReply(
                tool_calls=(ToolCall(id="w", name=WRITE, arguments={"path": "draft.md", "text": "协作样本"}),)
            ),
            ModelReply(text="已写入文件"),
            ModelReply(
                tool_calls=(ToolCall(id="s", name=SEARCH, arguments={"pattern": "*.md", "query": "协作"}),)
            ),
            ModelReply(
                tool_calls=(
                    ToolCall(id="e", name=EDIT, arguments={"path": "draft.md", "old": "样本", "new": "完成"}),
                )
            ),
            ModelReply(tool_calls=(ToolCall(id="d", name=DELIVER, arguments={"path": "draft.md"}),)),
            ModelReply(tool_calls=(ToolCall(id="r", name=READ, arguments={"path": "draft.md"}),)),
            ModelReply(text="已读回"),
            ModelReply(text="新任务"),
        ]
    )
    _use(monkeypatch, provider)
    base = f"/api/v1/teams/{team['id']}"
    access = client.get(base + "/readiness").json()["access"]
    assert "spawn_subagent" in access[agent["id"]]
    assert READ in access[agent["id"]] and WRITE not in access[agent["id"]]
    assert WRITE in access[writer["id"]]
    monkeypatch.setattr(settings, "executor_enabled", True)
    monkeypatch.setattr(settings, "executor_network_mode", "none")
    monkeypatch.setattr(settings, "executor_sandbox_backend", "docker")
    mode = "?desktop=true" if desktop else "?docker=true" if docker else ""
    session = client.post(base + "/sessions" + mode).json()["id"]
    board = base + "/sessions/" + session
    assert client.get(board).json()["status"] == "pending"
    result = client.post(base + "/runs", json={"conversation_id": session, "message": "合作"})
    assert result.status_code == 200, result.text
    assert "协作完成" in str(provider.calls[-1][-1])
    assert "download_url" in str(provider.calls[-2][-1])
    assert "协作样本" in str(provider.calls[-4][-1])
    assert client.get(board).json()["files"] == ["draft.md"]
    assert client.get(board + "/files?path=draft.md").json()["text"] == "协作完成"
    assert client.get(board + "/files?path=../draft.md").status_code == 422
    monkeypatch.setattr(settings, "executor_enabled", True)
    monkeypatch.setattr(settings, "executor_network_mode", "none")
    monkeypatch.setattr(settings, "executor_sandbox_backend", "docker")

    builds = []

    async def build(self, **kwargs):
        assert kwargs["require_offline"]
        folder = kwargs["workspace_dir"]
        cache = folder / "project" / "build.cache"
        if builds:
            assert cache.read_bytes() == b"first"
        cache.write_bytes(b"first")
        builds.append(True)
        assert (folder / "project" / "draft.md").read_text(encoding="utf8") == "协作完成"
        (folder / "output").mkdir()
        (folder / "output" / "report.bin").write_bytes(b"\xff\x00")
        return SimpleNamespace(
            status="succeeded",
            exit_code=0,
            stdout="",
            stderr="",
            artifacts=[ExecutorArtifact(path="report.bin", size=2)],
        )

    monkeypatch.setattr(actions.ExecutorClient, "run", build)
    child_id = client.get(board).json()["members"][0]["id"]
    with SessionLocal() as db:
        driver = managed.workspace_driver(db, child_id, writer["id"])
        asyncio.run(
            managed.managed_action(driver, WRITE, {"path": "package.json", "text": '{"scripts":{"build":"test"}}'})
        )
        args = {"files": ["package.json", "draft.md"], "script": "build", "output": "report.bin"}
        with pytest.raises(managed.AppError):
            asyncio.run(
                managed.managed_action(driver, managed.RUN, args, db=db, run_id=child_id, offered=[managed.RUN])
            )
        build_result = asyncio.run(
            managed.managed_action(driver, managed.RUN, args, db=db, run_id=child_id, offered=[WRITE, managed.RUN])
        )
        assert build_result["output"] == "report.bin"
        if docker:
            db.commit()
            assert build_result["project_revision"] >= 2
            asyncio.run(
                managed.managed_action(
                    driver, managed.RUN, args, db=db, run_id=child_id, offered=[WRITE, managed.RUN]
                )
            )
            assert len(builds) == 2
        host = managed.workspace_driver(db, result.json()["run_id"], agent["id"])
        initial = asyncio.run(managed.managed_action(host, READ, {"path": "draft.md"}))
        stale = {"path": "draft.md", "text": "旧版本覆盖", "expected_sha256": initial["sha256"]}
        asyncio.run(managed.managed_action(driver, WRITE, {"path": "draft.md", "text": "新版本"}))
        with pytest.raises(managed.AppError) as conflict:
            asyncio.run(managed.managed_action(driver, WRITE, stale))
        assert conflict.value.status_code == 409
        current = asyncio.run(managed.managed_action(host, READ, {"path": "draft.md"}))
        assert current["text"] == "新版本"
        merged = {**stale, "text": "协作完成", "expected_sha256": current["sha256"]}
        asyncio.run(managed.managed_action(driver, WRITE, merged))
        assert (
            asyncio.run(managed.managed_action(host, READ, {"path": "report.bin", "encoding": "base64"}))["text"]
            == "/wA="
        )
    assert client.get(board + "/files?path=report.bin").json()["binary"]
    assert (
        client.post(
            board + "/review", json={"run_id": result.json()["run_id"], "accept": False, "note": "补充证据"}
        ).status_code
        == 200
    )
    assert client.get(board).json()["review"]["note"] == "补充证据"
    other = client.post(base + "/runs", json={"message": "新任务"}).json()["user_message"]["conversation_id"]
    assert client.get(base + "/sessions/" + other + "/files").json()["files"] == []
    if desktop:
        assert (root / "draft.md").read_text(encoding="utf8") == "协作完成"
        config.write_text(str(tmp_path), encoding="utf8")
        assert client.get(board + "/files").status_code == 403


def test_reviewer_scope(client, agent, monkeypatch):
    writer = _agent(client, "执行者")
    outsider = _agent(client, "外部评审")
    team = _team(client, agent, _members((writer, "写作"))).json()
    with SessionLocal() as db:
        ensure_spawn_tool(db)
        db.commit()
    _allow_spawn(client, agent["id"])
    call = _delegate(writer["id"])
    call.tool_calls[0].arguments["reviewer_agent_id"] = outsider["id"]
    _use(monkeypatch, ScriptedProvider([call, ModelReply(text="评审不在团队内")]))
    result = client.post(f"/api/v1/teams/{team['id']}/runs", json={"message": "评审"})
    rows = client.get("/api/v1/tool-invocations", params={"run_id": result.json()["run_id"]}).json()["items"]
    assert rows[0]["error_code"] == "policy_denied"


def test_delegation_outside_the_team_is_denied(client, agent, monkeypatch):
    writer = _agent(client, "写手")
    outsider = _agent(client, "外部 Agent")
    provider = ScriptedProvider([_delegate(outsider["id"]), ModelReply(text="换个人做")])
    _use(monkeypatch, provider)
    team = _team(client, agent, _members((writer, "写"))).json()
    _register_spawn_tool(client)
    _allow_spawn(client, agent["id"])

    response = client.post(f"/api/v1/teams/{team['id']}/runs", json={"message": "写诗"})
    assert response.status_code == 200, response.text

    run_id = response.json()["run_id"]
    invocations = client.get(
        "/api/v1/tool-invocations", params={"run_id": run_id, "tool_name": "spawn_subagent"}
    ).json()
    record = invocations["items"][0]
    assert record["status"] == "denied"
    assert record["error_code"] == "policy_denied"
    assert "成员" in record["error_message"]


def test_candidate_scope(client, agent, monkeypatch):
    writer = _agent(client, "执行者")
    outsider = _agent(client, "外部评审")
    team = _team(client, agent, _members((writer, "写作"))).json()
    with SessionLocal() as db:
        ensure_spawn_tool(db)
        db.commit()
    _allow_spawn(client, agent["id"])
    call = _delegate(writer["id"])
    call.tool_calls[0].arguments["candidate_agent_ids"] = [outsider["id"]]
    _use(monkeypatch, ScriptedProvider([call, ModelReply(text="评审不在团队内")]))
    result = client.post(f"/api/v1/teams/{team['id']}/runs", json={"message": "评审"})
    rows = client.get("/api/v1/tool-invocations", params={"run_id": result.json()["run_id"]}).json()["items"]
    assert rows[0]["error_code"] == "policy_denied"

"""沙箱脚本节点：开关、审批后重跑、输出契约与失败语义。"""

from __future__ import annotations

import json
from pathlib import Path

from app.core.config import settings
from app.services.execution.executor_client import ExecutorRun
from app.workflows import nodes as workflow_nodes


def _fake_run(stdout: str = '{"ok": true}', status: str = "succeeded", stderr: str = ""):
    class FakeExecutor:
        calls: list[dict] = []

        async def run(self, **kwargs):
            FakeExecutor.calls.append(kwargs)
            return ExecutorRun(
                status=status,
                exit_code=0 if status == "succeeded" else 1,
                stdout=stdout,
                stderr=stderr,
                stdout_truncated=False,
                stderr_truncated=False,
                stdout_binary=False,
                stderr_binary=False,
                duration_ms=5,
                artifacts=[],
                workspace_dir=Path("."),
            )

    return FakeExecutor


def _spec(code: str = "print(json.dumps({'ok': True}))", **extra) -> dict:
    node = {
        "id": "shape",
        "kind": "script",
        "code": code,
        "input": {"nums": "{{input.nums}}"},
        **extra,
    }
    return {"name": "脚本", "nodes": [node]}


def _definition(client, spec: dict) -> dict:
    response = client.post(
        "/api/v1/workflow-definitions", json={"name": "脚本流程", "spec": spec}
    )
    assert response.status_code == 201, response.text
    return response.json()


def _run(client, workflow_id: str, nums: list[int] | None = None) -> dict:
    response = client.post(
        f"/api/v1/workflow-definitions/{workflow_id}/runs",
        json={"input": {"nums": nums or [1, 2, 3]}},
    )
    assert response.status_code == 202, response.text
    return response.json()


def _detail(client, execution_id: str) -> dict:
    response = client.get(f"/api/v1/workflow-executions/{execution_id}")
    assert response.status_code == 200
    return response.json()


def test_script_disabled_by_default(client, monkeypatch):
    monkeypatch.setattr(settings, "workflow_script_node_enabled", False)
    workflow = _definition(client, _spec())
    execution = _run(client, workflow["id"])
    body = _detail(client, execution["id"])
    assert body["status"] == "failed"
    assert "script_disabled" in json.dumps(body)


def test_script_requires_approval_then_reruns(client, monkeypatch):
    monkeypatch.setattr(settings, "workflow_script_node_enabled", True)
    monkeypatch.setattr(settings, "workflow_script_require_approval", True)
    fake = _fake_run('{"total": 6}')
    monkeypatch.setattr(workflow_nodes, "ExecutorClient", lambda: fake())

    workflow = _definition(client, _spec("print(json.dumps({'total': sum(data['nums'])}))"))
    execution = _run(client, workflow["id"])
    pending = _detail(client, execution["id"])
    assert pending["status"] == "waiting_approval"
    assert fake.calls == [], "审批前不能执行脚本"

    approved = client.post(
        f"/api/v1/workflow-executions/{execution['id']}/approve",
        json={"approved": True, "reason": "同意"},
    )
    assert approved.status_code == 200, approved.text
    body = _detail(client, execution["id"])
    assert body["status"] == "succeeded"
    assert body["output"]["nodes"]["shape"] == {"total": 6}
    assert len(fake.calls) == 1


def test_script_rejected_does_not_execute(client, monkeypatch):
    monkeypatch.setattr(settings, "workflow_script_node_enabled", True)
    monkeypatch.setattr(settings, "workflow_script_require_approval", True)
    fake = _fake_run()
    monkeypatch.setattr(workflow_nodes, "ExecutorClient", lambda: fake())

    workflow = _definition(client, _spec())
    execution = _run(client, workflow["id"])
    rejected = client.post(
        f"/api/v1/workflow-executions/{execution['id']}/approve",
        json={"approved": False, "reason": "不行"},
    )
    assert rejected.status_code == 200
    body = _detail(client, execution["id"])
    assert body["status"] == "failed"
    assert "approval_rejected" in json.dumps(body)
    assert fake.calls == []


def test_script_without_approval_runs_directly(client, monkeypatch):
    monkeypatch.setattr(settings, "workflow_script_node_enabled", True)
    monkeypatch.setattr(settings, "workflow_script_require_approval", False)
    fake = _fake_run('{"ok": true}')
    monkeypatch.setattr(workflow_nodes, "ExecutorClient", lambda: fake())

    workflow = _definition(client, _spec())
    execution = _run(client, workflow["id"])
    body = _detail(client, execution["id"])
    assert body["status"] == "succeeded"
    assert body["output"]["nodes"]["shape"] == {"ok": True}
    # 代码、镜像与超时都来自节点/服务端配置
    call = fake.calls[0]
    assert call["runtime"] == "python"
    assert "print(json.dumps" in call["command"]
    assert "data = _data['input']" in call["command"]


def test_non_dict_json_is_wrapped(client, monkeypatch):
    monkeypatch.setattr(settings, "workflow_script_node_enabled", True)
    monkeypatch.setattr(settings, "workflow_script_require_approval", False)
    fake = _fake_run("[1, 2, 3]")
    monkeypatch.setattr(workflow_nodes, "ExecutorClient", lambda: fake())

    workflow = _definition(client, _spec("print('[1,2,3]')"))
    execution = _run(client, workflow["id"])
    body = _detail(client, execution["id"])
    assert body["status"] == "succeeded"
    assert body["output"]["nodes"]["shape"] == {"result": [1, 2, 3]}


def test_invalid_stdout_fails(client, monkeypatch):
    monkeypatch.setattr(settings, "workflow_script_node_enabled", True)
    monkeypatch.setattr(settings, "workflow_script_require_approval", False)
    fake = _fake_run("not json")
    monkeypatch.setattr(workflow_nodes, "ExecutorClient", lambda: fake())

    workflow = _definition(client, _spec("print('not json')"))
    execution = _run(client, workflow["id"])
    body = _detail(client, execution["id"])
    assert body["status"] == "failed"
    assert "script_output_invalid" in json.dumps(body)


def test_script_failure_includes_stderr(client, monkeypatch):
    monkeypatch.setattr(settings, "workflow_script_node_enabled", True)
    monkeypatch.setattr(settings, "workflow_script_require_approval", False)
    fake = _fake_run("", status="failed", stderr="Traceback: boom")
    monkeypatch.setattr(workflow_nodes, "ExecutorClient", lambda: fake())

    workflow = _definition(client, _spec("raise SystemExit(1)"))
    execution = _run(client, workflow["id"])
    body = _detail(client, execution["id"])
    assert body["status"] == "failed"
    assert "Traceback: boom" in json.dumps(body)


def test_definition_validates_script_fields(client):
    bad_runtime = _spec(runtime="javascript")
    response = client.post(
        "/api/v1/workflow-definitions",
        json={"name": "bad", "spec": bad_runtime},
    )
    assert response.status_code == 422

    no_code = {"name": "x", "nodes": [{"id": "s", "kind": "script"}]}
    assert (
        client.post(
            "/api/v1/workflow-definitions", json={"name": "bad", "spec": no_code}
        ).status_code
        == 422
    )

    too_long = _spec(timeout_seconds=999)
    assert (
        client.post(
            "/api/v1/workflow-definitions", json={"name": "bad", "spec": too_long}
        ).status_code
        == 422
    )

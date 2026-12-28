"""持久化工作流（V0.4）：进程内后端、幂等续跑、失败语义。

Temporal 后端需要真实服务，这里只验证「没配置/没装依赖时给出可读错误」；
真实 Temporal 路径见 docs/features/workflows/durable-workflows.md 的未验证说明。
"""

from __future__ import annotations

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.entities import Run, WorkflowExecution
from app.services.agents.runtime import agent_runtime as agent_runtime_module
from app.services.model_providers.model_gateway import ModelReply, StreamDone


class ScriptedProvider:
    def __init__(self, replies: list[ModelReply], *, boom: bool = False) -> None:
        self._replies = list(replies)
        self.calls = 0
        self.boom = boom

    async def generate(self, *, model, messages, tools=None):
        self.calls += 1
        if self.boom:
            raise RuntimeError("模型炸了")
        return self._replies.pop(0) if self._replies else ModelReply(text="ok")

    async def stream(self, *, model, messages, tools=None):
        yield StreamDone(reply=await self.generate(model=model, messages=messages, tools=tools))


def _use(monkeypatch, provider) -> None:
    monkeypatch.setattr(agent_runtime_module, "get_model_provider", lambda: provider)


def _start(client, conversation_id: str, content: str = "你好"):
    return client.post(
        "/api/v1/workflows/agent-runs",
        json={"conversation_id": conversation_id, "content": content},
    )


def _messages(client, conversation_id: str) -> list[dict]:
    return client.get(f"/api/v1/conversations/{conversation_id}/messages").json()["items"]


# ---------------------------------------------------------------------------
# 正常路径
# ---------------------------------------------------------------------------


def test_workflow_runs_the_agent_and_records_output(client, conversation, monkeypatch):
    provider = ScriptedProvider([ModelReply(text="流程完成", prompt_tokens=3, completion_tokens=2)])
    _use(monkeypatch, provider)

    response = _start(client, conversation["id"])
    assert response.status_code == 202, response.text
    execution_id = response.json()["id"]

    body = client.get(f"/api/v1/workflows/{execution_id}").json()
    assert body["status"] == "succeeded"
    assert body["step"] == 3
    assert body["output"]["answer"] == "流程完成"
    assert body["output"]["run_id"].startswith("run_")
    assert provider.calls == 1

    messages = _messages(client, conversation["id"])
    assert [item["role"] for item in messages] == ["user", "assistant"]


def test_workflow_rejects_unknown_conversation(client):
    response = client.post(
        "/api/v1/workflows/agent-runs",
        json={"conversation_id": "no-such-conversation", "content": "hi"},
    )
    assert response.status_code == 404


def test_viewer_cannot_start_a_workflow(client, conversation, make_key):
    viewer = make_key("viewer")
    response = client.post(
        "/api/v1/workflows/agent-runs",
        json={"conversation_id": conversation["id"], "content": "hi"},
        headers={"Authorization": f"Bearer {viewer}"},
    )
    assert response.status_code == 403


def test_workflow_is_tenant_scoped(client, conversation, tenant_key, monkeypatch):
    _use(monkeypatch, ScriptedProvider([ModelReply(text="ok")]))
    execution_id = _start(client, conversation["id"]).json()["id"]

    other = tenant_key("tenant-b")
    response = client.get(
        f"/api/v1/workflows/{execution_id}",
        headers={"Authorization": f"Bearer {other}"},
    )
    assert response.status_code == 404


# ---------------------------------------------------------------------------
# 幂等与续跑
# ---------------------------------------------------------------------------


def test_resume_after_a_crash_does_not_call_the_model_twice(client, conversation, monkeypatch):
    """模拟「respond 已提交、但进程在写 output 之前挂了」。"""
    provider = ScriptedProvider([ModelReply(text="只该跑一次")])
    _use(monkeypatch, provider)

    execution_id = _start(client, conversation["id"]).json()["id"]
    assert provider.calls == 1

    with SessionLocal() as db:
        execution = db.get(WorkflowExecution, execution_id)
        execution.status = "running"
        execution.step = 1
        execution.output = None
        execution.finished_at = None
        db.commit()

    resumed = client.post(f"/api/v1/workflows/{execution_id}/resume")
    assert resumed.status_code == 200, resumed.text
    body = resumed.json()
    assert body["status"] == "succeeded"

    # 模型没有被再调一次，消息也没有重复
    assert provider.calls == 1
    assert len(_messages(client, conversation["id"])) == 2


def test_interrupted_run_is_failed_instead_of_replayed(client, conversation, monkeypatch):
    """Run 存在但没成功：不能重跑（可能已产生副作用），只能显式失败。"""
    provider = ScriptedProvider([ModelReply(text="不该被调用")])
    _use(monkeypatch, provider)

    execution_id = _start(client, conversation["id"]).json()["id"]
    with SessionLocal() as db:
        execution = db.get(WorkflowExecution, execution_id)
        run_id = execution.payload["run_id"]
        execution.status = "running"
        execution.step = 1
        execution.output = None
        execution.finished_at = None
        # 造一个「跑了但没成功」的运行，覆盖掉刚才成功的那条
        run = db.get(Run, run_id)
        run.status = "failed"
        db.commit()

    resumed = client.post(f"/api/v1/workflows/{execution_id}/resume").json()
    assert resumed["status"] == "failed"
    assert resumed["error_code"] == "workflow_interrupted"
    assert provider.calls == 1


def test_failed_workflow_is_not_auto_retried(client, conversation, monkeypatch):
    _use(monkeypatch, ScriptedProvider([], boom=True))

    execution_id = _start(client, conversation["id"]).json()["id"]
    body = client.get(f"/api/v1/workflows/{execution_id}").json()
    assert body["status"] == "failed"
    assert body["error_code"] == "workflow_error"

    again = client.post(f"/api/v1/workflows/{execution_id}/resume")
    assert again.status_code == 409


def test_resume_is_idempotent_for_finished_workflows(client, conversation, monkeypatch):
    _use(monkeypatch, ScriptedProvider([ModelReply(text="完成")]))
    execution_id = _start(client, conversation["id"]).json()["id"]

    resumed = client.post(f"/api/v1/workflows/{execution_id}/resume")
    assert resumed.status_code == 200
    assert resumed.json()["status"] == "succeeded"


# ---------------------------------------------------------------------------
# 后端选择
# ---------------------------------------------------------------------------


def test_unknown_backend_is_rejected_explicitly(client, conversation, monkeypatch):
    monkeypatch.setattr(settings, "workflow_backend", "temporal-but-misspelled")
    response = _start(client, conversation["id"])
    assert response.status_code == 503
    assert "WORKFLOW_BACKEND" in response.json()["error"]["message"]


def test_temporal_backend_without_the_package_is_a_clear_failure(client, conversation, monkeypatch):
    """没装 temporalio（或连不上服务）时，执行记录要写明原因，而不是静默挂住。"""
    monkeypatch.setattr(settings, "workflow_backend", "temporal")
    response = _start(client, conversation["id"])
    assert response.status_code == 202

    body = client.get(f"/api/v1/workflows/{response.json()['id']}").json()
    assert body["status"] == "failed"
    assert body["error_code"] == "backend_unavailable"

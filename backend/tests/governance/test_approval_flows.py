"""多级审批（串行审批链）与审批超时。"""

from __future__ import annotations

from datetime import timedelta

from app.db.session import SessionLocal
from app.models.entities import Run, ToolApproval, ToolInvocation, now_utc
from app.services.agents import agent_runtime as agent_runtime_module
from app.services.governance.approvals import expire_overdue
from app.services.model_providers.model_gateway import ModelProvider, ModelReply, StreamDone, ToolCall

ECHO_SCHEMA = {
    "type": "object",
    "properties": {"text": {"type": "string"}},
    "required": ["text"],
    "additionalProperties": False,
}


class ScriptedProvider(ModelProvider):
    def __init__(self, replies: list[ModelReply]) -> None:
        self._replies = list(replies)

    async def generate(self, *, model, messages, tools=None):
        if not self._replies:
            raise AssertionError("provider 调用次数超出脚本预期")
        return self._replies.pop(0)

    async def stream(self, *, model, messages, tools=None):
        yield StreamDone(reply=await self.generate(model=model, messages=messages, tools=tools))


def _use(monkeypatch, provider) -> None:
    monkeypatch.setattr(agent_runtime_module, "get_model_provider", lambda: provider)


def _tool_call(text: str = "hi") -> ModelReply:
    return ModelReply(
        text="", tool_calls=(ToolCall(id="call_1", name="echo", arguments={"text": text}),)
    )


def _flow(client, *, steps: list[dict], name: str = "two-step") -> dict:
    response = client.post(
        "/api/v1/approval-flows",
        json={"name": name, "description": "测试审批链", "steps": steps},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _tool(client, agent, *, flow_id: str | None = None, requires_approval: bool = False):
    response = client.post(
        "/api/v1/tools",
        json={
            "name": "echo",
            "description": "回显",
            "input_schema": ECHO_SCHEMA,
            "requires_approval": requires_approval,
            "approval_flow_id": flow_id,
        },
    )
    assert response.status_code == 201, response.text
    rule = client.post(
        "/api/v1/policy-rules",
        json={"agent_id": agent["id"], "tool_name": "echo", "effect": "allow"},
    )
    assert rule.status_code == 201, rule.text
    return response.json()


def _send(client, conversation_id: str):
    return client.post(
        f"/api/v1/conversations/{conversation_id}/messages", json={"content": "帮我回显"}
    )


def _headers(raw: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {raw}"}


def test_flow_runs_every_step_in_order(
    client, agent, conversation, monkeypatch, make_key
):
    developer = make_key("developer")
    flow = _flow(
        client,
        steps=[
            {"title": "主管", "required_roles": ["admin"]},
            {"title": "开发负责人", "required_roles": ["developer"]},
        ],
    )
    _tool(client, agent, flow_id=flow["id"])
    _use(monkeypatch, ScriptedProvider([_tool_call(), ModelReply(text="完成")]))

    created = _send(client, conversation["id"])
    assert created.status_code == 202, created.text
    body = created.json()
    approval_id = body["approval_id"]
    assert body["total_steps"] == 2
    assert body["step"] == 1

    # 第一步：admin 批准后仍停在 pending
    first = client.post(f"/api/v1/approvals/{approval_id}/approve", json={"reason": "ok"})
    assert first.status_code == 202, first.text
    assert first.json()["step"] == 2

    with SessionLocal() as db:
        approval = db.get(ToolApproval, approval_id)
        assert approval.status == "pending"
        assert approval.current_step == 1
        assert db.get(Run, body["run_id"]).status == "waiting_approval"
        # 工具还没执行
        assert db.get(ToolInvocation, approval.invocation_id).status == "pending_approval"

    # 第二步：developer 批准后才执行并续跑
    second = client.post(
        f"/api/v1/approvals/{approval_id}/approve",
        json={"reason": "ok"},
        headers=_headers(developer),
    )
    assert second.status_code == 200, second.text
    assert second.json()["assistant_message"]["content"] == "完成"

    with SessionLocal() as db:
        approval = db.get(ToolApproval, approval_id)
        assert approval.status == "approved"
        assert db.get(Run, body["run_id"]).status == "succeeded"
        assert db.get(ToolInvocation, approval.invocation_id).status == "succeeded"

    # 决策历史：两步都在
    detail = client.get(f"/api/v1/approvals/{approval_id}").json()
    decisions = detail["decisions"]
    assert [item["step"] for item in decisions] == [1, 2]
    assert {item["decision"] for item in decisions} == {"approved"}


def test_wrong_role_cannot_approve_step(client, agent, conversation, monkeypatch, make_key):
    developer = make_key("developer")
    flow = _flow(client, steps=[{"title": "仅管理员", "required_roles": ["admin"]}])
    _tool(client, agent, flow_id=flow["id"])
    _use(monkeypatch, ScriptedProvider([_tool_call(), ModelReply(text="完成")]))

    created = _send(client, conversation["id"]).json()
    denied = client.post(
        f"/api/v1/approvals/{created['approval_id']}/approve",
        json={},
        headers=_headers(developer),
    )
    assert denied.status_code == 403
    with SessionLocal() as db:
        assert db.get(Run, created["run_id"]).status == "waiting_approval"


def test_reject_at_second_step_stops_everything(
    client, agent, conversation, monkeypatch, make_key
):
    developer = make_key("developer")
    flow = _flow(
        client,
        steps=[
            {"title": "主管", "required_roles": ["admin"]},
            {"title": "开发负责人", "required_roles": ["developer"]},
        ],
    )
    _tool(client, agent, flow_id=flow["id"])
    provider = ScriptedProvider([_tool_call(), ModelReply(text="已取消")])
    _use(monkeypatch, provider)

    created = _send(client, conversation["id"]).json()
    assert (
        client.post(f"/api/v1/approvals/{created['approval_id']}/approve", json={}).status_code
        == 202
    )
    rejected = client.post(
        f"/api/v1/approvals/{created['approval_id']}/reject",
        json={"reason": "第二步不同意"},
        headers=_headers(developer),
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["assistant_message"]["content"] == "已取消"

    with SessionLocal() as db:
        approval = db.get(ToolApproval, created["approval_id"])
        assert approval.status == "rejected"
        assert db.get(Run, created["run_id"]).status == "succeeded"
        # 工具始终没有执行
        assert db.get(ToolInvocation, approval.invocation_id).status == "pending_approval"


def test_policy_rule_can_override_flow(client, agent, conversation, monkeypatch, make_key):
    """工具本身不需要审批，但命中的 allow 规则带了审批链。"""
    developer = make_key("developer")
    flow = _flow(client, steps=[{"title": "安全", "required_roles": ["developer"]}])
    _tool(client, agent, flow_id=None, requires_approval=False)
    rule = client.post(
        "/api/v1/policy-rules",
        json={
            "agent_id": agent["id"],
            "tool_name": "echo",
            "effect": "allow",
            "priority": 200,
            "approval_flow_id": flow["id"],
        },
    )
    assert rule.status_code == 201, rule.text
    _use(monkeypatch, ScriptedProvider([_tool_call(), ModelReply(text="完成")]))

    created = _send(client, conversation["id"])
    assert created.status_code == 202, created.text
    assert created.json()["total_steps"] == 1

    done = client.post(
        f"/api/v1/approvals/{created.json()['approval_id']}/approve",
        json={},
        headers=_headers(developer),
    )
    assert done.status_code == 200, done.text


def test_timeout_expires_approval_and_fails_run(client, agent, conversation, monkeypatch):
    flow = _flow(client, steps=[{"title": "等人", "required_roles": ["admin"]}])
    _tool(client, agent, flow_id=flow["id"])
    _use(monkeypatch, ScriptedProvider([_tool_call(), ModelReply(text="完成")]))

    created = _send(client, conversation["id"]).json()

    # 把过期时间直接拨到过去，避免测试 sleep
    with SessionLocal() as db:
        approval = db.get(ToolApproval, created["approval_id"])
        approval.expires_at = now_utc() - timedelta(seconds=1)
        db.commit()
        assert expire_overdue(db) == 1

    with SessionLocal() as db:
        approval = db.get(ToolApproval, created["approval_id"])
        assert approval.status == "expired"
        assert approval.decided_by.startswith("system")
        run = db.get(Run, created["run_id"])
        assert run.status == "failed"
        assert run.error_code == "approval_expired"

    # 已经过期就不能再批
    again = client.post(f"/api/v1/approvals/{created['approval_id']}/approve", json={})
    assert again.status_code == 409

    logs = client.get("/api/v1/audit-logs", params={"action": "tool.approval.expired"}).json()
    assert logs["total"] == 1


def test_timeout_does_not_touch_already_decided(client, agent, conversation, monkeypatch):
    flow = _flow(client, steps=[{"title": "一步", "required_roles": []}])
    _tool(client, agent, flow_id=flow["id"])
    _use(monkeypatch, ScriptedProvider([_tool_call(), ModelReply(text="完成")]))
    created = _send(client, conversation["id"]).json()

    client.post(f"/api/v1/approvals/{created['approval_id']}/approve", json={})
    with SessionLocal() as db:
        assert expire_overdue(db) == 0


def test_flow_crud_and_validation(client, make_key):
    created = _flow(client, steps=[{"title": "A", "required_roles": ["admin"]}])

    listed = client.get("/api/v1/approval-flows")
    assert listed.status_code == 200
    assert any(item["id"] == created["id"] for item in listed.json())

    updated = client.patch(
        f"/api/v1/approval-flows/{created['id']}",
        json={"steps": [{"title": "B"}, {"title": "C", "required_roles": ["developer"]}]},
    )
    assert updated.status_code == 200
    assert [step["title"] for step in updated.json()["steps"]] == ["B", "C"]

    # 未知角色
    bad = client.post(
        "/api/v1/approval-flows",
        json={"name": "bad", "steps": [{"required_roles": ["nope"]}]},
    )
    assert bad.status_code == 422

    # 未被引用：可以删
    assert client.delete(f"/api/v1/approval-flows/{created['id']}").status_code == 204


def test_delete_flow_in_use_is_conflict(client, agent):
    flow = _flow(client, steps=[{"title": "A"}])
    _tool(client, agent, flow_id=flow["id"])
    response = client.delete(f"/api/v1/approval-flows/{flow['id']}")
    assert response.status_code == 409

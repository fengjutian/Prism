"""Agent Loop 与工具治理的集成行为。"""

import asyncio
import json

import pytest

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.entities import Agent, PolicyRule, Run
from app.services.agents.runtime import agent_harness
from app.services.agents.runtime import agent_runtime as agent_runtime_module
from app.services.agents.runtime.agent_runtime import max_iterations_message
from app.services.agents.tools.capability_plan import CapabilityPlan
from app.services.agents.tools.run_tools import available_tool_specs
from app.services.model_providers.model_gateway import ModelProvider, ModelReply, StreamDone, ToolCall
from app.services.skills_catalog.builtin_skills import ensure_shell_exec_tool


class ScriptedProvider(ModelProvider):
    """按脚本依次返回回复，并记录每次调用的入参。"""

    def __init__(self, replies: list[ModelReply]) -> None:
        self._replies = list(replies)
        self.calls: list[dict] = []

    async def generate(self, *, model, messages, tools=None):
        self.calls.append({"messages": list(messages), "tools": tools})
        if not self._replies:
            raise AssertionError("provider 调用次数超出脚本预期")
        return self._replies.pop(0)

    async def stream(self, *, model, messages, tools=None):
        reply = await self.generate(model=model, messages=messages, tools=tools)
        yield StreamDone(reply=reply)


def _use(monkeypatch, provider: ScriptedProvider) -> None:
    monkeypatch.setattr(agent_runtime_module, "get_model_provider", lambda: provider)


def _echo_call(text: str, call_id: str = "call_1") -> ModelReply:
    return ModelReply(
        text="",
        tool_calls=(ToolCall(id=call_id, name="echo", arguments={"text": text}),),
    )


def _send(client, conversation, text: str = "帮我回显一下"):
    return client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": text},
    )


@pytest.mark.parametrize(
    ("reason", "hint"),
    [("unavailable", "检查工具"), ("denied", "受限"), ("probe_limit", "先完成哪一步"), ("", "工具状态")],
)
def test_tool_only_fallback_fails_run(client, conversation, monkeypatch, reason, hint):
    plan = CapabilityPlan(phase="fallback", reason=reason)
    monkeypatch.setattr(agent_harness, "CapabilityPlan", lambda: plan)
    _use(monkeypatch, ScriptedProvider([_echo_call("ignored")]))
    response = _send(client, conversation)
    assert response.status_code == 422, response.text
    assert "任务未完成" in response.text and hint in response.text
    with SessionLocal() as db:
        run = db.query(Run).filter_by(conversation_id=conversation["id"]).one()
        assert run.status == "failed"
        assert run.error_code == "tool_execution_failed"


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        (ModelReply(text="原站首页已成功打开；我正在确认现有工程结构与可写入口，随后直接落地首版。"), 422),
        (ModelReply(text="我会继续处理。", tool_calls=_echo_call("ignored").tool_calls), 422),
        (ModelReply(text="无法写入文件。可以手动保存以下内容。"), 200),
    ],
)
def test_fallback_progress_and_deliverables(client, conversation, monkeypatch, reply, expected):
    plan = CapabilityPlan(
        phase="fallback",
        reason="unavailable",
        missing_tools=["workspace.managed_write"],
    )
    monkeypatch.setattr(agent_harness, "CapabilityPlan", lambda: plan)
    _use(monkeypatch, ScriptedProvider([reply]))
    response = _send(client, conversation)
    assert response.status_code == expected, response.text
    if expected == 422:
        assert "不会自动继续" in response.text
    else:
        assert reply.text in response.text
        content = response.json()["assistant_message"]["content"]
        assert "工具权限提示" in content
        assert "workspace.managed_write" in content


def test_only_allowed_tools_are_advertised_to_the_model(client, conversation, allow_echo, monkeypatch):
    provider = ScriptedProvider([ModelReply(text="好的")])
    _use(monkeypatch, provider)

    _send(client, conversation)

    advertised = provider.calls[0]["tools"]
    assert [spec["function"]["name"] for spec in advertised] == ["echo"]


def test_no_tool_is_advertised_when_policy_denies_all(client, conversation, echo_tool, monkeypatch):
    """工具已注册但没放行：模型连看都看不到它。"""
    provider = ScriptedProvider([ModelReply(text="好的")])
    _use(monkeypatch, provider)

    _send(client, conversation)

    assert provider.calls[0]["tools"] is None


def test_bound_but_denied_tool_is_disclosed_in_system_prompt(client, agent, conversation, echo_tool, monkeypatch):
    client.patch(f"/api/v1/agents/{agent['id']}", json={"tool_names": [echo_tool["name"]]})
    provider = ScriptedProvider([ModelReply(text="我会说明限制")])
    _use(monkeypatch, provider)

    response = _send(client, conversation)
    assert response.status_code == 200, response.text
    system_prompt = provider.calls[0]["messages"][0]["content"]
    assert "[运行能力限制]" in system_prompt
    assert "未授权工具：echo" in system_prompt
    assert "不要声称已经使用这些能力完成任务" in system_prompt


def test_tool_call_is_executed_then_final_answer(client, conversation, allow_echo, monkeypatch):
    provider = ScriptedProvider([_echo_call("hi"), ModelReply(text="最终答案")])
    _use(monkeypatch, provider)

    response = _send(client, conversation)
    assert response.status_code == 200

    body = response.json()
    assert body["assistant_message"]["content"] == "最终答案"

    invocations = client.get("/api/v1/tool-invocations", params={"run_id": body["run_id"]}).json()
    assert invocations["total"] == 1
    record = invocations["items"][0]
    assert record["status"] == "succeeded"
    assert record["conversation_id"] == conversation["id"]
    assert record["result"] == {"text": "hi"}


def test_tool_result_is_fed_back_to_the_model(client, conversation, allow_echo, monkeypatch):
    provider = ScriptedProvider([_echo_call("hi"), ModelReply(text="最终答案")])
    _use(monkeypatch, provider)

    _send(client, conversation)

    second_call_messages = provider.calls[1]["messages"]
    tool_messages = [m for m in second_call_messages if m["role"] == "tool"]
    assert len(tool_messages) == 1

    payload = json.loads(tool_messages[0]["content"])
    assert tool_messages[0]["tool_call_id"] == "call_1"
    assert payload["status"] == "succeeded"
    assert payload["result"] == {"text": "hi"}


def test_denied_tool_call_is_reported_back_not_executed(client, conversation, echo_tool, monkeypatch):
    """模型请求一个未被放行的工具：拒绝原因要回灌给模型，而不是假装成功。"""
    provider = ScriptedProvider([_echo_call("hi"), ModelReply(text="我无法调用该工具")])
    _use(monkeypatch, provider)

    response = _send(client, conversation)
    body = response.json()
    content = body["assistant_message"]["content"]
    assert content.startswith("我无法调用该工具")
    assert "工具权限提示" in content
    assert "echo" in content

    invocations = client.get("/api/v1/tool-invocations", params={"run_id": body["run_id"]}).json()
    assert invocations["items"][0]["status"] == "denied"
    assert invocations["items"][0]["error_code"] == "policy_denied"

    tool_message = [m for m in provider.calls[1]["messages"] if m["role"] == "tool"][0]
    payload = json.loads(tool_message["content"])
    assert payload["status"] == "denied"
    assert payload["error"]["code"] == "policy_denied"


def test_invalid_arguments_from_model_are_denied(client, conversation, allow_echo, monkeypatch):
    bad_call = ModelReply(
        text="",
        tool_calls=(ToolCall(id="call_1", name="echo", arguments={"text": 123}),),
    )
    provider = ScriptedProvider([bad_call, ModelReply(text="参数不对，我换个方式")])
    _use(monkeypatch, provider)

    body = _send(client, conversation).json()
    invocations = client.get("/api/v1/tool-invocations", params={"run_id": body["run_id"]}).json()
    assert invocations["items"][0]["status"] == "denied"
    assert invocations["items"][0]["error_code"] == "tool_arguments_invalid"


def test_unknown_tool_request_is_denied(client, conversation, monkeypatch):
    hallucinated = ModelReply(
        text="",
        tool_calls=(ToolCall(id="call_1", name="rm_rf", arguments={}),),
    )
    provider = ScriptedProvider([hallucinated, ModelReply(text="没有这个工具")])
    _use(monkeypatch, provider)

    body = _send(client, conversation).json()
    invocations = client.get("/api/v1/tool-invocations", params={"run_id": body["run_id"]}).json()
    assert invocations["items"][0]["error_code"] == "tool_not_found"


def test_loop_stops_at_max_iterations(client, conversation, allow_echo, monkeypatch):
    # Keep this behavioral test fast even when the production default supports long-running tasks.
    monkeypatch.setattr(settings, "max_tool_iterations", 3)
    limit = settings.max_tool_iterations
    provider = ScriptedProvider([_echo_call(str(i)) for i in range(limit + 2)])
    _use(monkeypatch, provider)

    body = _send(client, conversation).json()

    assert body["assistant_message"]["content"] == max_iterations_message(limit)
    assert len(provider.calls) == limit

    invocations = client.get("/api/v1/tool-invocations", params={"run_id": body["run_id"]}).json()
    assert invocations["total"] == limit


def test_unchanged_tool_results_block_third_call(client, conversation, allow_echo, monkeypatch):
    provider = ScriptedProvider([_echo_call("again") for _ in range(3)] + [ModelReply(text="done")])
    _use(monkeypatch, provider)
    body = _send(client, conversation).json()
    invocations = client.get("/api/v1/tool-invocations", params={"run_id": body["run_id"]}).json()
    assert invocations["total"] == 2
    assert len(provider.calls) == 4


def test_tool_call_cap_stops_the_run_and_skips_extra_calls(client, conversation, allow_echo, monkeypatch):
    """运行时上限：一次运行最多执行 N 次工具；超出的调用不执行，运行以说明收尾。"""
    monkeypatch.setattr(settings, "max_tool_calls_per_run", 1)
    provider = ScriptedProvider(
        [
            ModelReply(
                text="",
                tool_calls=(
                    ToolCall(id="call_1", name="echo", arguments={"text": "a"}),
                    ToolCall(id="call_2", name="echo", arguments={"text": "b"}),
                ),
            ),
            ModelReply(text="不应该走到第二轮"),
        ]
    )
    _use(monkeypatch, provider)

    body = _send(client, conversation).json()

    assert "工具调用次数上限" in body["assistant_message"]["content"]
    # 第二轮请求没有发出去：上限在工具批量执行后就截断了。
    assert len(provider.calls) == 1

    invocations = client.get("/api/v1/tool-invocations", params={"run_id": body["run_id"]}).json()
    assert invocations["total"] == 1


def test_duration_cap_stops_the_run(client, conversation, allow_echo, monkeypatch):
    """运行时上限：时长到点即收尾，不再发第二轮请求。"""
    monkeypatch.setattr(settings, "max_run_seconds", 0.01)

    class SlowProvider(ScriptedProvider):
        async def generate(self, *, model, messages, tools=None):
            await asyncio.sleep(0.05)
            return await super().generate(model=model, messages=messages, tools=tools)

    provider = SlowProvider([_echo_call("hi"), ModelReply(text="不应该走到第二轮")])
    _use(monkeypatch, provider)

    body = _send(client, conversation).json()

    assert "时长上限" in body["assistant_message"]["content"]
    assert len(provider.calls) == 1


def test_unoffered_tool_call_is_denied(client, agent, conversation, allow_echo, monkeypatch):
    """模型只能调用本轮提供给它的工具：策略放行但未提供的工具也要拒绝。"""
    created = client.post(
        "/api/v1/tools",
        json={
            "name": "other_tool",
            "execution_type": "builtin",
            "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
        },
    )
    assert created.status_code == 201, created.text
    assert client.patch(f"/api/v1/agents/{agent['id']}", json={"tool_names": ["other_tool"]}).status_code == 200
    provider = ScriptedProvider([_echo_call("hi"), ModelReply(text="无法调用")])
    _use(monkeypatch, provider)

    body = _send(client, conversation).json()

    invocations = client.get("/api/v1/tool-invocations", params={"run_id": body["run_id"]}).json()
    assert invocations["items"][0]["status"] == "denied"
    assert invocations["items"][0]["error_code"] == "policy_denied"
    tool_message = [m for m in provider.calls[1]["messages"] if m["role"] == "tool"][0]
    assert "未在本轮提供" in tool_message["content"]


def test_shell_exec_is_not_offered_when_isolation_is_unavailable(client, agent, monkeypatch):
    """目录隔离开启、执行器未启用时，shell.exec 连 offered 列表都不能进。"""
    monkeypatch.setattr(settings, "executor_enabled", False)
    with SessionLocal() as db:
        ensure_shell_exec_tool(db)
        current = db.get(Agent, agent["id"])
        current.directory_guard_enabled = True
        db.add(PolicyRule(agent_id=agent["id"], tool_name="shell.exec", effect="allow", priority=100))
        db.commit()
        names = [spec["function"]["name"] for spec in available_tool_specs(db, agent=current)]
    assert "shell.exec" not in names

    monkeypatch.setattr(settings, "executor_enabled", True)
    monkeypatch.setattr(settings, "executor_sandbox_backend", "docker")
    monkeypatch.setattr(settings, "executor_network_mode", "none")
    with SessionLocal() as db:
        current = db.get(Agent, agent["id"])
        names = [spec["function"]["name"] for spec in available_tool_specs(db, agent=current)]
    assert "shell.exec" in names

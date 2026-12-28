"""上下文占用分解：让「预算被谁吃掉」看得见。

重点覆盖两件事：
1. 分解口径与 `build_messages` 对齐——刚装载完的上下文必然不超预算；
2. 工具循环里累积的工具结果**不受预算约束**，分解要能把它标出来。
"""

import json
import math

from app.core.config import settings
from app.core.prompt_defaults import DEFAULT_SYSTEM_PROMPT
from app.services.agents.runtime import agent_runtime as agent_runtime_module
from app.services.conversations.context import (
    ChatMessage,
    build_breakdown,
    build_messages,
    measure_messages,
    measure_overhead,
    measure_tool_specs,
    tokens_for_parts,
)
from app.services.model_providers.model_gateway import ModelProvider, ModelReply, StreamDone, ToolCall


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


def _events(client, run_id: str) -> list[dict]:
    return client.get(f"/api/v1/runs/{run_id}/events").json()["items"]


def _contexts(client, run_id: str, event_type: str) -> list[dict]:
    return [
        event["payload"]["context"]
        for event in _events(client, run_id)
        if event["type"] == event_type and "context" in event["payload"]
    ]


# ---------------------------------------------------------------------------
# 纯函数
# ---------------------------------------------------------------------------


def test_measure_messages_splits_by_role():
    messages = [
        ChatMessage(role="system", content="sys"),
        ChatMessage(role="user", content="hi"),
        {"role": "assistant", "content": "ok"},
        {"role": "tool", "tool_call_id": "c1", "content": "result"},
    ]
    system, history, tool = measure_messages(messages)

    assert system == 3
    assert history == 2 + 2
    assert tool == 6


def test_assistant_tool_call_arguments_are_counted():
    """只发工具调用的 assistant 消息 content 是空的，不能当成零成本消息。"""

    messages = [
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "c1",
                    "type": "function",
                    "function": {"name": "echo", "arguments": '{"text":"hi"}'},
                }
            ],
        }
    ]
    system, history, tool = measure_messages(messages)

    assert history == len("echo") + len('{"text":"hi"}')
    assert tool == 0


def test_overhead_matches_build_messages_accounting():
    """system 那条不算开销，其余每条 8——与 build_messages 同一口径。"""

    messages = [
        ChatMessage(role="system", content="s"),
        ChatMessage(role="user", content="u"),
        ChatMessage(role="assistant", content="a"),
    ]
    assert measure_overhead(messages) == 16
    assert measure_overhead([ChatMessage(role="system", content="s")]) == 0


def test_breakdown_totals_add_up():
    messages = [
        ChatMessage(role="system", content="sys"),
        ChatMessage(role="user", content="hi"),
        {"role": "tool", "tool_call_id": "c1", "content": "result"},
    ]
    breakdown = build_breakdown(
        budget_chars=1000,
        messages=messages,
        parts={"agent": 3, "skills": 0, "mode": 0, "memory": 0, "summary": 0},
        tool_spec_chars=50,
    )

    assert breakdown.used_chars == (
        breakdown.system_chars + breakdown.history_chars + breakdown.tool_result_chars + breakdown.overhead_chars
    )
    assert breakdown.request_chars == breakdown.used_chars + 50
    assert breakdown.kept_messages == 3
    assert not breakdown.over_budget


def test_breakdown_flags_over_budget():
    breakdown = build_breakdown(
        budget_chars=10,
        messages=[ChatMessage(role="user", content="x" * 100)],
        parts={},
    )

    assert breakdown.over_budget
    assert breakdown.used_chars > 10


def test_empty_parts_means_system_composition_is_unknown():
    """续跑时拿不到 system 的拼装过程：总量照实量，分项留 0 并标出来。"""

    breakdown = build_breakdown(
        budget_chars=1000,
        messages=[ChatMessage(role="system", content="sys")],
        parts={},
    )

    assert breakdown.system_parts_known is False
    assert breakdown.system_chars == 3
    assert breakdown.agent_prompt_chars == 0


def test_tool_specs_are_measured_outside_the_budget():
    """工具定义不在消息里，但每次请求都发给模型。"""

    specs = [{"type": "function", "function": {"name": "echo", "description": "d"}}]
    assert measure_tool_specs(specs) == len(json.dumps(specs[0], ensure_ascii=False))


def test_tokens_for_parts_add_up_to_the_total():
    """分项 token 之和 == 总字符折算出来的 token（累积舍入，不多不少）。"""

    parts = {"agent": 100, "skills": 3, "mode": 0, "memory": 64, "summary": 7}
    tokens = tokens_for_parts(parts)

    assert sum(tokens.values()) == math.ceil(sum(parts.values()) / 3.2)
    # 第一段拿到的就是它自己的 ceil
    assert tokens["agent"] == math.ceil(100 / 3.2)
    assert tokens["mode"] == 0


def test_breakdown_token_side_is_off_by_default():
    """开关关着：dataclass 里 token 字段全为 0，且不进 payload。"""

    breakdown = build_breakdown(
        budget_chars=1000,
        messages=[ChatMessage(role="user", content="hi")],
        parts={"agent": 3},
    )

    assert breakdown.used_tokens == 0
    assert breakdown.token_estimated is True
    assert "used_tokens" not in breakdown.to_dict()


def test_breakdown_token_segments_add_up():
    """开关打开：各分项 token 之和 == 总 token。"""

    breakdown = build_breakdown(
        budget_chars=1000,
        messages=[
            # system 消息比它的分项构成还长一点（真实情况：还有分隔符）。
            ChatMessage(role="system", content="sys prompt"),
            ChatMessage(role="user", content="hi"),
            {"role": "tool", "tool_call_id": "c1", "content": "result"},
        ],
        parts={"agent": 3, "skills": 5},
        tool_spec_chars=50,
        budget_tokens=math.ceil(1000 / 3.2),
        parts_tokens=tokens_for_parts({"agent": 3, "skills": 5}),
        token_breakdown_enabled=True,
    )

    assert (
        breakdown.system_tokens
        + breakdown.history_tokens
        + breakdown.tool_result_tokens
        + breakdown.overhead_tokens
        == breakdown.used_tokens
    )
    assert breakdown.used_tokens == math.ceil(breakdown.used_chars / 3.2)
    assert breakdown.request_tokens == breakdown.used_tokens + breakdown.tool_spec_tokens
    # system 内部的分项是 system 的子集，不会超过 system
    assert breakdown.agent_prompt_tokens + breakdown.skills_tokens <= breakdown.system_tokens


def test_loaded_context_never_exceeds_budget():
    """不变量：刚装载完的上下文，分解口径与 build_messages 完全一致。

    这条守的是「预算说了什么就等于什么」——差一个字符都不行。
    """

    system_prompt = "s" * 50
    history = [ChatMessage(role="user", content="h" * 100) for _ in range(10)]
    result = build_messages(system_prompt, history, max_chars=200)

    breakdown = build_breakdown(
        budget_chars=200,
        messages=result.messages,
        parts={"agent": 50},
    )

    assert breakdown.used_chars == result.used_chars
    assert not breakdown.over_budget


# ---------------------------------------------------------------------------
# 运行时：分解挂在运行事件里
# ---------------------------------------------------------------------------


def test_run_started_event_carries_context_breakdown(client, conversation, allow_echo, monkeypatch):
    provider = ScriptedProvider([ModelReply(text="好的")])
    _use(monkeypatch, provider)

    body = _send(client, conversation).json()

    contexts = _contexts(client, body["run_id"], "run.started")
    assert len(contexts) == 1
    context = contexts[0]

    assert context["budget_chars"] == settings.context_max_chars
    assert context["system_chars"] > 0
    # 默认 system_prompt 就是这段内置文本
    assert context["agent_prompt_chars"] == len(DEFAULT_SYSTEM_PROMPT)
    assert context["kept_messages"] >= 2
    assert context["over_budget"] is False
    assert context["request_chars"] == context["used_chars"] + context["tool_spec_chars"]


def test_model_request_event_carries_context_breakdown(client, conversation, allow_echo, monkeypatch):
    provider = ScriptedProvider([ModelReply(text="好的")])
    _use(monkeypatch, provider)

    body = _send(client, conversation).json()

    contexts = _contexts(client, body["run_id"], "model.request")
    assert len(contexts) == 1
    assert contexts[0]["tool_result_chars"] == 0
    assert contexts[0]["tool_spec_chars"] > 0, "工具定义要单独量出来"


def test_tool_results_accumulate_and_can_exceed_the_budget(client, conversation, allow_echo, monkeypatch):
    """工具循环里累积的工具结果不受预算约束——分解要能把它标出来。"""

    # 保证首轮系统指令完整，超限由工具结果触发。
    client.patch(f"/api/v1/agents/{conversation['agent_id']}", json={"system_prompt": "sys"})
    monkeypatch.setattr(settings, "context_max_chars", 300)
    provider = ScriptedProvider([_echo_call("h" * 500), ModelReply(text="最终答案")])
    _use(monkeypatch, provider)

    body = _send(client, conversation).json()

    contexts = _contexts(client, body["run_id"], "model.request")
    assert len(contexts) == 2
    first, second = contexts

    assert first["tool_result_chars"] == 0
    assert second["tool_result_chars"] > 0
    assert second["used_chars"] > first["used_chars"]
    # 预算只管初始装载；工具结果把请求撑出去了
    assert first["over_budget"] is False
    assert second["over_budget"] is True


def test_resumed_run_reports_system_composition_as_unknown(client, agent, conversation, monkeypatch):
    """从检查点续跑：拿不到 system 的拼装过程，不能编一个分项出来。"""

    tool = client.post(
        "/api/v1/tools",
        json={
            "name": "echo",
            "description": "需要人工审批的回显",
            "input_schema": {
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
                "additionalProperties": False,
            },
            "requires_approval": True,
        },
    )
    assert tool.status_code == 201, tool.text
    client.post(
        "/api/v1/policy-rules",
        json={
            "agent_id": agent["id"],
            "tool_name": "echo",
            "effect": "allow",
            "priority": 100,
        },
    )

    provider = ScriptedProvider([_echo_call("hi"), ModelReply(text="完成")])
    _use(monkeypatch, provider)
    created = _send(client, conversation).json()
    assert created["status"] == "waiting_approval"

    approved = client.post(f"/api/v1/approvals/{created['approval_id']}/approve", json={})
    assert approved.status_code == 200, approved.text

    contexts = _contexts(client, created["run_id"], "model.request")
    resumed = contexts[-1]

    assert resumed["system_parts_known"] is False
    assert resumed["agent_prompt_chars"] == 0
    assert resumed["system_chars"] > 0, "总量仍然照实量出来"
    assert resumed["tool_result_chars"] > 0


# ---------------------------------------------------------------------------
# 前后端字段契约
# ---------------------------------------------------------------------------

# frontend/src/types.ts 里 ContextBreakdown 接口声明的字段。
# 后端多一个少一个字段，前端就会静默地显示 undefined——所以钉住。
FRONTEND_BREAKDOWN_FIELDS = {
    "budget_chars",
    "used_chars",
    "system_chars",
    "agent_prompt_chars",
    "skills_chars",
    "mode_hint_chars",
    "memory_chars",
    "summary_chars",
    "history_chars",
    "tool_result_chars",
    "overhead_chars",
    "tool_spec_chars",
    "kept_messages",
    "dropped_messages",
    "truncated_newest",
    "system_parts_known",
    "over_budget",
    "request_chars",
}

# token 口径的字段：只在 CONTEXT_TOKEN_BREAKDOWN_ENABLED 打开时出现。
# 前端把它们当**可选**字段读（缺了就显示 —），所以这里也钉住两套。
FRONTEND_BREAKDOWN_TOKEN_FIELDS = {
    "budget_tokens",
    "used_tokens",
    "system_tokens",
    "agent_prompt_tokens",
    "skills_tokens",
    "mode_hint_tokens",
    "memory_tokens",
    "summary_tokens",
    "history_tokens",
    "tool_result_tokens",
    "overhead_tokens",
    "tool_spec_tokens",
    "token_estimated",
    "token_source",
    "request_tokens",
}

# frontend/src/types.ts 里 ContextTrim 接口声明的字段。
FRONTEND_TRIM_FIELDS = {
    "stage",
    "dropped_tool_groups",
    "truncated_tool_results",
    "dropped_history_messages",
    "saved_chars",
    "used_chars",
    "max_chars",
    "still_over_budget",
}

# 开关关着时 payload 的键名与顺序（序列化后的字节要与从前一致）。
EXPECTED_BREAKDOWN_KEY_ORDER = [
    "budget_chars",
    "used_chars",
    "system_chars",
    "agent_prompt_chars",
    "skills_chars",
    "mode_hint_chars",
    "memory_chars",
    "summary_chars",
    "history_chars",
    "tool_result_chars",
    "overhead_chars",
    "tool_spec_chars",
    "kept_messages",
    "dropped_messages",
    "truncated_newest",
    "system_parts_known",
    "over_budget",
    "request_chars",
]


def test_breakdown_payload_matches_the_frontend_contract(client, conversation, allow_echo, monkeypatch):
    """开关关着：payload 只有字符口径的字段（与从前逐字节一致）。"""

    provider = ScriptedProvider([ModelReply(text="好的")])
    _use(monkeypatch, provider)

    body = _send(client, conversation).json()

    context = _contexts(client, body["run_id"], "run.started")[0]
    assert set(context) == FRONTEND_BREAKDOWN_FIELDS


def test_breakdown_payload_adds_token_fields_when_enabled(client, conversation, allow_echo, monkeypatch):
    """开关打开：多出整组 token 字段，其余字段一个不少。"""

    monkeypatch.setattr(settings, "context_token_breakdown_enabled", True)
    provider = ScriptedProvider([ModelReply(text="好的")])
    _use(monkeypatch, provider)

    body = _send(client, conversation).json()

    context = _contexts(client, body["run_id"], "run.started")[0]
    assert set(context) == FRONTEND_BREAKDOWN_FIELDS | FRONTEND_BREAKDOWN_TOKEN_FIELDS
    assert context["token_estimated"] is True
    assert context["token_source"] == "chars-3.2"


def test_breakdown_payload_is_byte_identical_when_the_switch_is_off(client, conversation, allow_echo, monkeypatch):
    """默认配置（开关关）下 payload 与从前逐字节一致：一个 token 字段都没有。"""

    provider = ScriptedProvider([ModelReply(text="好的")])
    _use(monkeypatch, provider)

    body = _send(client, conversation).json()

    context = _contexts(client, body["run_id"], "run.started")[0]
    assert not [key for key in context if "token" in key]
    # 键名与顺序都钉住：序列化出来的字节要与从前一致。
    assert list(context) == EXPECTED_BREAKDOWN_KEY_ORDER


def test_token_segments_add_up_to_the_total(client, conversation, allow_echo, monkeypatch):
    """各分项 token 之和 == 总 token（累积舍入，不多不少）。"""

    monkeypatch.setattr(settings, "context_token_breakdown_enabled", True)
    provider = ScriptedProvider([ModelReply(text="好的")])
    _use(monkeypatch, provider)

    body = _send(client, conversation).json()

    context = _contexts(client, body["run_id"], "model.request")[0]
    assert (
        context["system_tokens"]
        + context["history_tokens"]
        + context["tool_result_tokens"]
        + context["overhead_tokens"]
        == context["used_tokens"]
    )
    assert context["request_tokens"] == context["used_tokens"] + context["tool_spec_tokens"]
    assert context["used_tokens"] == math.ceil(context["used_chars"] / 3.2)
    # 前端展示的那几行（含工具定义）加起来正好是请求总量
    assert (
        context["system_tokens"]
        + context["history_tokens"]
        + context["tool_result_tokens"]
        + context["overhead_tokens"]
        + context["tool_spec_tokens"]
        == context["request_tokens"]
    )
    assert context["budget_tokens"] == math.ceil(context["budget_chars"] / 3.2)


def test_trim_payload_matches_the_frontend_contract(client, conversation, allow_echo, monkeypatch):
    monkeypatch.setattr(settings, "context_max_chars", 1500)
    provider = ScriptedProvider(
        [
            _echo_call("h" * 500, "call_1"),
            _echo_call("h" * 500, "call_2"),
            ModelReply(text="最终答案"),
        ]
    )
    _use(monkeypatch, provider)

    body = _send(client, conversation).json()

    trimmed = [
        event["payload"]
        for event in _events(client, body["run_id"])
        if event["type"] == "context.trimmed" and event["payload"].get("stage") == "tool_loop"
    ]
    assert trimmed, "要裁出一次才能验契约"
    # stage 之外就是 ContextTrim 声明的那些字段
    assert set(trimmed[-1]) == FRONTEND_TRIM_FIELDS

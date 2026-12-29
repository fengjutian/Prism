"""上下文超预算裁剪：把超出预算的请求裁回去。

最要紧的不是"省了多少字符"，而是**裁完的序列仍然合法**：
assistant 声明了 N 个 tool_calls，就必须有 N 个 tool 结果跟着，
拆开会让 provider 直接拒（tool 消息缺 tool_call，或 tool_call 没有结果）。
"""

import json
from types import SimpleNamespace

from app.core import runtime_config
from app.core.config import settings
from app.services.agents.runtime import agent_runtime as agent_runtime_module
from app.services.agents.runtime.run_context import trim_context
from app.services.conversations.context import build_breakdown, trim_to_budget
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


def _echo_call(text: str, call_id: str) -> ModelReply:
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


# ---------------------------------------------------------------------------
# 夹具
# ---------------------------------------------------------------------------


def _system(text: str = "sys") -> dict:
    return {"role": "system", "content": text}


def _user(text: str) -> dict:
    return {"role": "user", "content": text}


def _group(call_ids: list[str], result_size: int = 100) -> list[dict]:
    """一组「assistant(tool_calls) + 它的 tool 结果」。"""
    assistant = {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "id": call_id,
                "type": "function",
                "function": {"name": "echo", "arguments": json.dumps({"text": "x"})},
            }
            for call_id in call_ids
        ],
    }
    tools = [
        {
            "role": "tool",
            "tool_call_id": call_id,
            "name": "echo",
            "content": "r" * result_size,
        }
        for call_id in call_ids
    ]
    return [assistant, *tools]


def _assert_legal(messages: list[dict], *, allow_incomplete_last: bool = False) -> None:
    """消息序列必须合法。

    每个带 tool_calls 的 assistant 后面必须紧跟**同样数量**的 tool 结果，
    且 tool_call_id 对得上。
    """
    index = 0
    total = len(messages)
    while index < total:
        message = messages[index]
        calls = message.get("tool_calls") if message.get("role") == "assistant" else None
        if not calls:
            index += 1
            continue
        following = []
        cursor = index + 1
        while cursor < total and messages[cursor].get("role") == "tool":
            following.append(messages[cursor])
            cursor += 1
        if len(following) != len(calls):
            if allow_incomplete_last and cursor >= total:
                return
            raise AssertionError(f"工具调用与结果不成对：声明 {len(calls)} 个，实际 {len(following)} 个")
        assert {m["tool_call_id"] for m in following} == {c["id"] for c in calls}
        index = cursor


# ---------------------------------------------------------------------------
# 纯函数
# ---------------------------------------------------------------------------


def test_no_trim_when_within_budget():
    messages = [_system(), _user("hi"), *_group(["c1"], 10)]
    outcome = trim_to_budget(messages, budget_chars=10_000)

    assert outcome.changed is False
    assert outcome.messages == messages
    assert outcome.still_over_budget is False
    assert outcome.saved_chars == 0


def test_drops_the_oldest_tool_group_when_over_budget():
    messages = [_system(), _user("hi"), *_group(["c1"], 500), *_group(["c2"], 500)]
    outcome = trim_to_budget(messages, budget_chars=900)

    assert outcome.dropped_tool_groups == 1
    assert outcome.changed
    assert [m["role"] for m in outcome.messages] == ["system", "user", "assistant", "tool"]
    assert outcome.used_chars <= 900
    _assert_legal(outcome.messages)


def test_never_drops_the_latest_tool_group():
    """最后一组是模型刚调的工具——它要知道结果，整组不能丢。"""

    messages = [_system(), _user("hi"), *_group(["c1"], 500)]
    outcome = trim_to_budget(messages, budget_chars=50)

    assert outcome.dropped_tool_groups == 0
    assert any(m["role"] == "tool" for m in outcome.messages)
    _assert_legal(outcome.messages)


def test_drops_oldest_history_to_make_room():
    messages = [
        _system(),
        _user("很旧的一轮"),
        _user("上一轮"),
        _user("当前输入"),
        *_group(["c1"], 500),
    ]
    outcome = trim_to_budget(messages, budget_chars=200)

    assert outcome.dropped_history_messages > 0
    contents = [m.get("content") for m in outcome.messages]
    assert "当前输入" in contents, "当前这次输入不能丢"
    assert "很旧的一轮" not in contents
    _assert_legal(outcome.messages)


def test_truncates_tool_payload_as_the_last_resort():
    """历史让完位还不够时，把工具结果压成占位（保留结构，只丢 payload）。"""

    messages = [_system(), _user("当前输入"), *_group(["c1", "c2"], 500)]
    outcome = trim_to_budget(messages, budget_chars=700)

    assert outcome.truncated_tool_results == 1
    tools = [m for m in outcome.messages if m["role"] == "tool"]
    assert len(tools) == 2
    # 旧的那条被压成占位
    assert "result_omitted" in tools[0]["content"]
    # 最新的那条内容没被动——模型最需要的就是它
    assert len(tools[-1]["content"]) == 500
    _assert_legal(outcome.messages)


def test_placeholder_keeps_status_and_stays_valid_json():
    messages = [_system(), _user("当前输入"), *_group(["c1", "c2"], 500)]
    outcome = trim_to_budget(messages, budget_chars=700)

    tools = [m for m in outcome.messages if m["role"] == "tool"]
    payload = json.loads(tools[0]["content"])
    assert payload["status"] == "succeeded"
    assert payload["result_omitted"] is True
    assert "tool_call_id" in tools[0]


def test_reports_still_over_budget_when_it_cannot_fit():
    """压不下就如实说，不假装压进去了。"""

    messages = [_system(), _user("当前输入"), *_group(["c1"], 5000)]
    outcome = trim_to_budget(messages, budget_chars=100)

    assert outcome.still_over_budget is True
    assert outcome.used_chars > 100


def test_does_not_mutate_the_caller_list():
    messages = [_system(), _user("hi"), *_group(["c1"], 500)]
    original = [dict(message) for message in messages]

    trim_to_budget(messages, budget_chars=50)

    assert messages == original


def test_outcome_used_chars_matches_the_breakdown_accounting():
    """裁剪用的口径必须和分解口径一致，否则两处的"超没超"会对不上。"""

    messages = [_system(), _user("hi"), *_group(["c1", "c2"], 300)]
    outcome = trim_to_budget(messages, budget_chars=1000)

    breakdown = build_breakdown(budget_chars=1000, messages=outcome.messages, parts={})
    assert outcome.used_chars == breakdown.used_chars


def test_trimming_never_breaks_the_sequence():
    """各种形状下裁完都必须合法——这是唯一的硬约束。"""

    shapes = [
        [_system(), _user("a"), _user("b"), *_group(["c1"], 400)],
        [_system(), _user("a"), *_group(["c1"], 400), *_group(["c2"], 400)],
        [_system(), _user("a"), *_group(["c1", "c2", "c3"], 200)],
        [_system(), *_group(["c1"], 50), *_group(["c2"], 50), *_group(["c3"], 50)],
    ]
    for messages in shapes:
        for budget in (10, 50, 120, 300, 800, 5000):
            outcome = trim_to_budget(messages, budget_chars=budget)
            _assert_legal(outcome.messages)
            if outcome.still_over_budget:
                assert outcome.used_chars > budget


# ---------------------------------------------------------------------------
# 运行时
# ---------------------------------------------------------------------------


def test_tool_loop_trims_and_records_the_event(client, conversation, allow_echo, monkeypatch):
    # 系统提示词固定成短文本。默认提示词 500+ 字符，会把 1500 的预算撑成
    # 「连一组工具结果都装不下」——那样测的就不再是「裁掉旧的一组」，
    # 而是「怎么裁都超」，本用例的前提就没了。
    client.patch(
        f"/api/v1/agents/{conversation['agent_id']}",
        json={"system_prompt": "sys"},
    )
    # 预算给到「两组工具调用装不下、裁掉一组正好装下」的量级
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
        event
        for event in _events(client, body["run_id"])
        if event["type"] == "context.trimmed" and event["payload"].get("stage") == "tool_loop"
    ]
    assert trimmed, "工具循环超预算时必须记裁剪事件"
    payload = trimmed[-1]["payload"]
    assert payload["dropped_tool_groups"] == 1
    assert payload["saved_chars"] > 0
    assert payload["used_chars"] <= 1500
    assert payload["still_over_budget"] is False

    # 旧的那组工具调用（call_1）真的被裁掉了，最新的那组还在
    sent = provider.calls[-1]["messages"]
    assert not any(m.get("tool_call_id") == "call_1" for m in sent)
    assert any(m.get("tool_call_id") == "call_2" for m in sent)
    _assert_legal(sent)


def test_trimmed_request_is_not_over_budget(client, conversation, allow_echo, monkeypatch):
    # 同 test_tool_loop_trims_and_records_the_event：默认提示词太大，
    # 换成短文本后 1500 的预算才对应「一组工具结果装得下」。
    client.patch(
        f"/api/v1/agents/{conversation['agent_id']}",
        json={"system_prompt": "sys"},
    )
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

    contexts = [
        event["payload"]["context"]
        for event in _events(client, body["run_id"])
        if event["type"] == "model.request"
    ]
    assert contexts[-1]["over_budget"] is False
    assert contexts[-1]["used_chars"] <= 1500


def test_runtime_reports_still_over_budget_when_it_cannot_fit(client, conversation, allow_echo, monkeypatch):
    """预算小到连最新一组工具结果都装不下：如实报，不假装压进去了。"""

    # 保证首轮系统指令完整，超限由工具结果触发。
    client.patch(f"/api/v1/agents/{conversation['agent_id']}", json={"system_prompt": "sys"})
    monkeypatch.setattr(settings, "context_max_chars", 100)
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
        event
        for event in _events(client, body["run_id"])
        if event["type"] == "context.trimmed" and event["payload"].get("stage") == "tool_loop"
    ]
    assert trimmed
    assert trimmed[-1]["payload"]["still_over_budget"] is True
    # 序列仍然合法——压不下不等于可以拆散
    _assert_legal(provider.calls[-1]["messages"])


def test_periodic_compaction_uses_soft_budget(monkeypatch):
    original = runtime_config.get_setting
    values = {
        "context_max_chars": 1000,
        "context_compact_interval_turns": 8,
        "context_summary_trigger_ratio": 0.5,
    }
    monkeypatch.setattr(
        runtime_config,
        "get_setting",
        lambda key, *args, **kwargs: values.get(key, original(key, *args, **kwargs)),
    )
    events = []
    state = SimpleNamespace(
        messages=[_system(), _user("hi"), *_group(["call_1"], 500), *_group(["call_2"], 500)],
        recorder=SimpleNamespace(event=lambda name, **payload: events.append((name, payload))),
        run_id="periodic",
    )
    trim_context(state, turn=8)
    periodic = [
        payload for name, payload in events if name == "context.trimmed" and payload.get("stage") == "periodic"
    ]
    assert periodic
    assert periodic[0]["dropped_tool_groups"] == 1
    _assert_legal(state.messages)


def test_trim_can_be_turned_off(client, conversation, allow_echo, monkeypatch):
    monkeypatch.setattr(settings, "context_max_chars", 1500)
    monkeypatch.setattr(settings, "context_tool_loop_trim_enabled", False)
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
        event
        for event in _events(client, body["run_id"])
        if event["type"] == "context.trimmed" and event["payload"].get("stage") == "tool_loop"
    ]
    assert not trimmed, "开关关掉就不该裁"
    # 一条都没裁：旧的那组还在消息里
    sent = provider.calls[-1]["messages"]
    assert any(m.get("tool_call_id") == "call_1" for m in sent)
    assert any(m.get("tool_call_id") == "call_2" for m in sent)

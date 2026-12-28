"""人设的**运行时切换**。

人设原本是「创建时烘进 system prompt」的一次性产物——Agent 建好之后
运行中改不了。这条用例守住新口径：

1. **人设是叠加层**：不改写 `Agent.system_prompt` 字段本身；
2. **切换只影响之后的消息**：历史里的旧人设产物不动；
3. **没人设的 Agent 逐字节不变**：默认路径不能被拖累；
4. **写了不存在的代号 → 422**：不存在的代号不该先进库再报错；
5. **切换要留审计**：改变 Agent 行为是敏感操作。
"""

from __future__ import annotations

from app.services.agents.runtime import agent_runtime as agent_runtime_module
from app.services.model_providers.model_gateway import ModelProvider, ModelReply, StreamDone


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


def _send(client, conversation, text: str = "你好"):
    return client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": text},
    )


def _system_text(provider: ScriptedProvider, index: int = 0) -> str:
    """从某次调用里取出 system 消息的正文。"""
    messages = provider.calls[index]["messages"]
    for message in messages:
        role = message.get("role") if isinstance(message, dict) else None
        if role == "system":
            return str(message.get("content", ""))
    raise AssertionError("这次调用没有 system 消息")


# ---------------------------------------------------------------------------
# 1. 叠加层
# ---------------------------------------------------------------------------


def test_persona_is_injected_into_the_system_prompt(client, agent, conversation, monkeypatch):
    """设了人设的 Agent，运行时 system prompt 含人设内容。"""
    response = client.patch(f"/api/v1/agents/{agent['id']}", json={"persona_code": "INTJ"})
    assert response.status_code == 200, response.text
    assert response.json()["persona_code"] == "INTJ"

    provider = ScriptedProvider([ModelReply(text="好的")])
    _use(monkeypatch, provider)
    _send(client, conversation)

    system_text = _system_text(provider)
    assert "INTJ" in system_text
    assert "行为准则" in system_text


def test_persona_does_not_overwrite_the_written_prompt(client, agent, conversation, monkeypatch):
    """人设是叠加层：用户手写的提示词必须还在。"""
    client.patch(
        f"/api/v1/agents/{agent['id']}",
        json={"system_prompt": "这是我自己写的提示词", "persona_code": "INTJ"},
    )

    provider = ScriptedProvider([ModelReply(text="好的")])
    _use(monkeypatch, provider)
    _send(client, conversation)

    system_text = _system_text(provider)
    assert "这是我自己写的提示词" in system_text
    assert "INTJ" in system_text


def test_agent_without_persona_is_byte_identical(client, agent, conversation, monkeypatch):
    """没人设的 Agent：Agent 自己写的提示词逐字节不变，且没有注入人设内容。

    注意：运行时会在 system 提示词后面追加一段「本轮能力指引」
    （`services/agents/tools/capability_plan.py`，2026-12-22 起），所以这里断言的是
    **Agent 那部分**逐字节不变，而不是整条 system 消息等于 Agent 的提示词。
    """
    provider = ScriptedProvider([ModelReply(text="好的")])
    _use(monkeypatch, provider)
    _send(client, conversation)

    system_text = _system_text(provider)
    assert "人设：" not in system_text
    assert "行为准则" not in system_text
    assert system_text.startswith(agent["system_prompt"])


# ---------------------------------------------------------------------------
# 2. 切换只影响之后的消息
# ---------------------------------------------------------------------------


def test_switching_persona_only_affects_later_messages(client, agent, conversation, monkeypatch):
    """切换后新消息带新人设，之前的历史不动。"""
    provider = ScriptedProvider([ModelReply(text="第一轮")])
    _use(monkeypatch, provider)
    _send(client, conversation, "第一轮的问题")
    first_system = _system_text(provider)

    client.patch(f"/api/v1/agents/{agent['id']}", json={"persona_code": "ENFP"})

    provider2 = ScriptedProvider([ModelReply(text="第二轮")])
    _use(monkeypatch, provider2)
    _send(client, conversation, "第二轮的问题")

    assert "INTJ" not in first_system
    second_system = _system_text(provider2)
    assert "ENFP" in second_system
    assert "INTJ" not in second_system

    # 历史里的消息没被改写
    messages = client.get(f"/api/v1/conversations/{conversation['id']}/messages").json()
    contents = [item["content"] for item in messages["items"]]
    assert "第一轮的问题" in contents
    assert "第二轮的问题" in contents


def test_clearing_persona_removes_the_overlay(client, agent, conversation, monkeypatch):
    """显式传 null = 清掉人设。"""
    client.patch(f"/api/v1/agents/{agent['id']}", json={"persona_code": "INTJ"})
    response = client.patch(f"/api/v1/agents/{agent['id']}", json={"persona_code": None})
    assert response.status_code == 200, response.text
    assert response.json()["persona_code"] is None

    provider = ScriptedProvider([ModelReply(text="好的")])
    _use(monkeypatch, provider)
    _send(client, conversation)

    assert "人设：" not in _system_text(provider)


# ---------------------------------------------------------------------------
# 3. 校验
# ---------------------------------------------------------------------------


def test_unknown_persona_code_is_rejected(client, agent):
    """不存在的代号 → 422，不该先进库再报错。"""
    response = client.patch(f"/api/v1/agents/{agent['id']}", json={"persona_code": "ZZZZ"})
    assert response.status_code == 422, response.text


def test_persona_code_is_normalized(client, agent):
    """代号大小写不敏感，统一存大写。"""
    response = client.patch(f"/api/v1/agents/{agent['id']}", json={"persona_code": "intj"})
    assert response.status_code == 200, response.text
    assert response.json()["persona_code"] == "INTJ"


# ---------------------------------------------------------------------------
# 4. 审计
# ---------------------------------------------------------------------------


def test_switching_persona_is_audited(client, agent):
    """切换人设改变 Agent 的行为：必须留审计。"""
    client.patch(f"/api/v1/agents/{agent['id']}", json={"persona_code": "INTJ"})

    logs = client.get("/api/v1/audit-logs", params={"action": "agent.persona.changed"}).json()
    assert logs["total"] == 1
    detail = logs["items"][0]["detail"]
    assert detail["from"] == ""
    assert detail["to"] == "INTJ"
    assert detail["scope"] == "future-messages-only"


def test_unchanged_persona_does_not_write_an_extra_audit(client, agent):
    """没改人设就不该多出一条审计。"""
    client.patch(f"/api/v1/agents/{agent['id']}", json={"persona_code": "INTJ"})
    client.patch(f"/api/v1/agents/{agent['id']}", json={"persona_code": "INTJ"})

    logs = client.get("/api/v1/audit-logs", params={"action": "agent.persona.changed"}).json()
    assert logs["total"] == 1

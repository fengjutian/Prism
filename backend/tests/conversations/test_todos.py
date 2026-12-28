"""会话级待办：持久化 + 每轮注入。

两个断言分别对应两个失败模式：
1. 工具不落库 → 续跑/压缩后计划丢失；
2. 落库了但不注入 → 模型看不见，等于没存。
"""

from __future__ import annotations

import pytest

from app.db.session import SessionLocal
from app.models.entities import Conversation
from app.services.agents.runtime import agent_runtime as agent_runtime_module
from app.services.conversations.todos import normalize_todos, todos_block
from app.services.model_providers.model_gateway import ModelProvider, ModelReply, StreamDone, TextDelta, ToolCall
from app.services.tooling.builtin.todos import ensure_todo_tool


@pytest.fixture
def write_todos_registered(client) -> None:
    """把 write_todos 注册进工具注册表。

    平台在租户播种时注册它（见 services/skills_catalog/builtin_skills.py），
    但测试的 clean_tables 每个用例前都会清空 tool_definitions，注册表因此是空的。
    工具没注册 = 模型这一轮看不到它 = 即使策略放行也会被「未在本轮提供给模型」拒绝，
    于是清单不会落库。补一次注册，行为就与真实部署一致了。

    策略那边不用管：write_todos 在 DEFAULT_ALLOWED_TOOLS 里，没有规则命中时默认放行。
    """
    with SessionLocal() as db:
        ensure_todo_tool(db)
        db.commit()


def test_write_todos_persists_to_conversation(client, conversation, write_todos_registered):
    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={
            "content": (
                'CALL:write_todos {"todos": '
                '[{"content": "探索原站", "status": "in_progress"}, '
                '{"content": "实现首页", "status": "pending"}]}'
            )
        },
    )
    assert response.status_code == 200, response.text

    with SessionLocal() as db:
        row = db.get(Conversation, conversation["id"])
        assert [todo["content"] for todo in row.todos] == ["探索原站", "实现首页"]
        assert row.todos[0]["status"] == "in_progress"


def test_unfinished_plan_gets_one_correction_before_delivery(
    client, conversation, write_todos_registered, monkeypatch
):
    calls = []

    class PlanProvider(ModelProvider):
        async def stream(self, *, model, messages, tools=None):
            calls.append(messages[0]["content"])
            if len(calls) == 1:
                yield StreamDone(
                    reply=ModelReply(
                        text="",
                        tool_calls=(
                            ToolCall(
                                id="t",
                                name="write_todos",
                                arguments={"todos": [{"content": "核对", "status": "pending"}]},
                            ),
                        ),
                    )
                )
                return
            yield TextDelta(text="全部完成")
            yield StreamDone(reply=ModelReply(text="全部完成"))

    monkeypatch.setattr(agent_runtime_module, "get_model_provider", PlanProvider)
    result = client.post(f"/api/v1/conversations/{conversation['id']}/messages", json={"content": "执行并核对"})
    assert result.status_code == 200, result.text
    # 四轮：①write_todos ②自检纠正一轮 ③交付验收门禁的「补做未完成待办」一轮 ④最终交付。
    # 旧口径只有三轮：门禁落地后，未完成的待办会先给一次继续的机会（completion_gate）。
    assert len(calls) == 4
    assert "运行自检" in calls[-1]
    assert "未能确认" in result.text


def test_normalize_drops_bad_entries():
    todos = normalize_todos(
        [
            {"content": "A", "status": "in_progress"},
            {"content": "  "},
            {"content": "B", "status": "nope"},
            "not-a-dict",
        ]
    )

    assert todos == [
        {"content": "A", "status": "in_progress"},
        {"content": "B", "status": "pending"},
    ]


def test_todos_block_renders_statuses():
    block = todos_block(
        [
            {"content": "探索原站", "status": "completed"},
            {"content": "实现首页", "status": "in_progress"},
        ]
    )

    assert "## 当前待办" in block
    assert "[已完成] 探索原站" in block
    assert "[进行中] 实现首页" in block
    assert todos_block([]) == ""


def test_next_turn_injects_todos_into_system_prompt(client, conversation, monkeypatch):
    with SessionLocal() as db:
        row = db.get(Conversation, conversation["id"])
        row.todos = [{"content": "复刻首页", "status": "in_progress"}]
        db.commit()

    class Capture(ModelProvider):
        def __init__(self) -> None:
            self.calls: list[list[dict]] = []

        async def generate(self, *, model, messages, tools=None):
            self.calls.append(list(messages))
            return ModelReply(text="好的")

        async def stream(self, *, model, messages, tools=None):
            yield StreamDone(reply=await self.generate(model=model, messages=messages, tools=tools))

    provider = Capture()
    monkeypatch.setattr(agent_runtime_module, "get_model_provider", lambda: provider)

    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "继续"},
    )
    assert response.status_code == 200, response.text

    system_prompt = next(message["content"] for message in provider.calls[0] if message["role"] == "system")
    assert "## 当前待办" in system_prompt
    assert "复刻首页" in system_prompt

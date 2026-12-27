"""Code Mode：Monty 沙箱与工具网关的衔接。"""

import asyncio

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.entities import PolicyRule, Run, ToolDefinition
from app.services.agents import agent_runtime as agent_runtime_module
from app.services.execution import code_mode
from app.services.model_providers.model_gateway import ModelProvider, ModelReply, StreamDone, ToolCall


class ScriptedProvider(ModelProvider):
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


def test_run_code_mode_calls_tool_and_collects_output():
    seen: list[tuple[str, dict]] = []

    async def invoke(name: str, arguments: dict):
        seen.append((name, arguments))
        return {"echo": arguments["text"]}

    result = asyncio.run(
        code_mode.run_code_mode(
            code=(
                "r = await call_tool('echo', {'text': 'hi'})\n"
                "print(r['echo'])\n"
                "r"
            ),
            allowed_tools=[{"name": "echo", "description": "回显"}],
            invoke=invoke,
            use_shared_pool=False,
        )
    )

    assert result["ok"] is True
    assert result["result"] == {"echo": "hi"}
    assert "hi" in result["stdout"]
    assert seen == [("echo", {"text": "hi"})]


def test_run_code_mode_blocks_unlisted_tool():
    seen: list[tuple[str, dict]] = []

    async def invoke(name: str, arguments: dict):
        seen.append((name, arguments))
        return "unexpected"

    result = asyncio.run(
        code_mode.run_code_mode(
            code=(
                "blocked = False\n"
                "try:\n"
                "    await call_tool('shell.exec', {'command': 'whoami'})\n"
                "except RuntimeError:\n"
                "    blocked = True\n"
                "blocked"
            ),
            allowed_tools=[],
            invoke=invoke,
            use_shared_pool=False,
        )
    )

    assert result["ok"] is True
    assert result["result"] is True
    assert seen == []


def test_run_code_mode_exposes_tool_functions_and_streams_print_output():
    seen: list[tuple[str, dict]] = []
    chunks: list[tuple[str, str]] = []

    async def invoke(name: str, arguments: dict):
        seen.append((name, arguments))
        return {"ok": True, **arguments}

    result = asyncio.run(
        code_mode.run_code_mode(
            code=(
                "tools = await list_tools()\n"
                "names = [item['function'] for item in tools]\n"
                "print('hello')\n"
                "r = await echo(text='hi')\n"
                "(names, r)"
            ),
            allowed_tools=[{"name": "echo", "description": "回显"}],
            invoke=invoke,
            on_output=lambda stream, text: chunks.append((stream, text)),
            use_shared_pool=False,
        )
    )

    assert result["ok"] is True
    assert result["result"][0] == ["echo"]
    assert result["result"][1] == {"ok": True, "text": "hi"}
    assert seen == [("echo", {"text": "hi"})]
    assert "hello\n" in "".join(text for stream, text in chunks if stream == "stdout")
    assert result["stdout"] == "hello\n"


def test_run_code_mode_type_checks_tool_arguments_before_running():
    seen: list[tuple[str, dict]] = []

    async def invoke(name: str, arguments: dict):
        seen.append((name, arguments))
        return arguments

    result = asyncio.run(
        code_mode.run_code_mode(
            code="await echo(text=123)",
            allowed_tools=[
                {
                    "name": "echo",
                    "description": "回显",
                    "input_schema": {
                        "type": "object",
                        "properties": {"text": {"type": "string"}},
                        "required": ["text"],
                    },
                }
            ],
            invoke=invoke,
            use_shared_pool=False,
        )
    )

    assert result["ok"] is False
    assert "invalid-argument-type" in result["error"]
    assert seen == []


def test_run_code_mode_type_checks_enum_and_array_arguments():
    tool = {
        "name": "search",
        "description": "按模式搜索",
        "input_schema": {
            "type": "object",
            "properties": {
                "mode": {"enum": ["fast", "safe"]},
                "ids": {"type": "array", "items": {"type": "integer"}},
            },
            "required": ["mode", "ids"],
        },
    }

    async def invoke(name: str, arguments: dict):
        return arguments

    def run(code: str) -> dict:
        return asyncio.run(
            code_mode.run_code_mode(
                code=code,
                allowed_tools=[tool],
                invoke=invoke,
                use_shared_pool=False,
            )
        )

    assert run("await search(mode='fast', ids=[1, 2])")["ok"] is True
    assert run("await search(mode='slow', ids=[1, 2])")["ok"] is False
    assert run("await search(mode='fast', ids=['x'])")["ok"] is False


def test_shared_pool_is_reused_and_closed():
    async def scenario() -> bool:
        first = await code_mode._shared_pool()
        second = await code_mode._shared_pool()
        await code_mode.shutdown_code_mode_pool()
        third = await code_mode._shared_pool()
        await code_mode.shutdown_code_mode_pool()
        return first is second and first is not third

    assert asyncio.run(scenario()) is True


def test_allowed_tools_respects_policy_and_approval(client, agent, echo_tool, allow_echo, monkeypatch):
    monkeypatch.setattr(settings, "code_mode_allow_write", False)

    with SessionLocal() as db:
        tool = db.query(ToolDefinition).filter_by(name="echo").one()
        # 默认只读：echo 不是只读，不进入 Code Mode
        assert code_mode.allowed_code_mode_tools(db, agent_id=agent["id"], offered_tools=["echo"]) == []

        tool.read_only = True
        db.commit()
        assert [item["name"] for item in code_mode.allowed_code_mode_tools(
            db, agent_id=agent["id"], offered_tools=["echo"]
        )] == ["echo"]

        # deferred 的工具不暴露，避免绕过渐进式加载
        assert (
            code_mode.allowed_code_mode_tools(
                db, agent_id=agent["id"], offered_tools=["echo"], deferred_tools=["echo"]
            )
            == []
        )
        # 需要人工审批的工具不进入 Code Mode
        tool.requires_approval = True
        db.commit()
        assert code_mode.allowed_code_mode_tools(db, agent_id=agent["id"], offered_tools=["echo"]) == []

        # 策略拒绝的工具不进入 Code Mode
        tool.requires_approval = False
        db.commit()
        db.query(PolicyRule).filter_by(tool_name="echo").delete()
        db.commit()
        assert code_mode.allowed_code_mode_tools(db, agent_id=agent["id"], offered_tools=["echo"]) == []


def test_code_mode_nested_calls_count_toward_run_tool_calls(client, conversation, allow_echo, monkeypatch):
    monkeypatch.setattr(settings, "code_mode_enabled", True)
    monkeypatch.setattr(settings, "code_mode_allow_write", True)
    provider = ScriptedProvider(
        [
            ModelReply(
                text="",
                tool_calls=(
                    ToolCall(
                        id="call_code",
                        name="code_mode.run",
                        arguments={
                            "code": (
                                "await call_tool('echo', {'text': 'a'})\n"
                                "await call_tool('echo', {'text': 'b'})\n"
                                "'done'"
                            )
                        },
                    ),
                ),
            ),
            ModelReply(text="完成"),
        ]
    )
    monkeypatch.setattr(agent_runtime_module, "get_model_provider", lambda: provider)

    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "帮我回显两次"},
    )
    assert response.status_code == 200, response.text

    with SessionLocal() as db:
        run = db.query(Run).filter_by(id=response.json()["run_id"]).one()
        # 外层 code_mode.run 一次 + 两次嵌套 call_tool
        assert run.tool_calls == 3


def test_code_mode_run_is_offered_and_nested_call_uses_gateway(client, conversation, allow_echo, monkeypatch):
    monkeypatch.setattr(settings, "code_mode_enabled", True)
    monkeypatch.setattr(settings, "code_mode_allow_write", True)
    provider = ScriptedProvider(
        [
            ModelReply(
                text="",
                tool_calls=(
                    ToolCall(
                        id="call_code",
                        name="code_mode.run",
                        arguments={
                            "code": (
                                "r = await call_tool('echo', {'text': 'hi'})\n"
                                "print(r['text'])\n"
                                "r['text']"
                            )
                        },
                    ),
                ),
            ),
            ModelReply(text="最终答案"),
        ]
    )
    monkeypatch.setattr(agent_runtime_module, "get_model_provider", lambda: provider)

    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "帮我回显 hi"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["assistant_message"]["content"] == "最终答案"

    names = [spec["function"]["name"] for spec in provider.calls[0]["tools"]]
    assert "code_mode.run" in names
    assert "echo" in names

    invocations = client.get("/api/v1/tool-invocations", params={"run_id": response.json()["run_id"]}).json()
    echo_calls = [item for item in invocations["items"] if item["tool_name"] == "echo"]
    assert len(echo_calls) == 1
    assert echo_calls[0]["status"] == "succeeded"
    assert echo_calls[0]["result"] == {"text": "hi"}

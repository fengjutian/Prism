"""Code Mode：Monty 沙箱与工具网关的衔接。"""

import asyncio
import hashlib
import hmac
import json
import sys
from pathlib import Path

import pytest

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.entities import PolicyRule, Run, RunEvent, ToolApproval, ToolDefinition, ToolInvocation
from app.services.agents import agent_runtime as agent_runtime_module
from app.services.execution import code_mode, code_mode_snapshot
from app.services.model_providers.model_gateway import ModelProvider, ModelReply, StreamDone, ToolCall
from app.services.tooling.core.output_schemas import output_schema_for

_EXECUTOR_FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "fake_executor.py"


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
            code=("r = await call_tool('echo', {'text': 'hi'})\nprint(r['echo'])\nr"),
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
    assert result["error_type"] == "type_check"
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


def test_run_code_mode_type_checks_nested_typed_dict_arguments():
    tool = {
        "name": "configure",
        "description": "配置",
        "input_schema": {
            "type": "object",
            "properties": {
                "options": {
                    "type": "object",
                    "properties": {
                        "limit": {"type": "integer"},
                        "tags": {"type": "array", "items": {"type": "string"}},
                    },
                    "required": ["limit"],
                    "additionalProperties": False,
                }
            },
            "required": ["options"],
            "additionalProperties": False,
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

    assert run("await configure(options={'limit': 5, 'tags': ['a']})")["ok"] is True
    assert run("await configure(options={'limit': 'five'})")["ok"] is False
    assert run("await configure(options={'tags': ['a']})")["ok"] is False


def test_run_code_mode_type_checks_tool_return_typed_dict():
    tool = {
        "name": "configure",
        "description": "配置",
        "input_schema": {
            "type": "object",
            "properties": {},
            "required": [],
            "additionalProperties": False,
        },
        "output_schema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer"},
                "tags": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["limit"],
            "additionalProperties": False,
        },
    }

    async def invoke(name: str, arguments: dict):
        return {"limit": 5}

    def run(code: str) -> dict:
        return asyncio.run(
            code_mode.run_code_mode(
                code=code,
                allowed_tools=[tool],
                invoke=invoke,
                use_shared_pool=False,
            )
        )

    assert run("r = await configure()\nr['limit'] + 1")["result"] == 6
    assert run("r = await configure()\nr['limit'].upper()")["ok"] is False


def test_tool_output_schema_round_trips_and_validates(client):
    schema = {
        "type": "object",
        "properties": {"ok": {"type": "boolean"}},
        "required": ["ok"],
        "additionalProperties": False,
    }
    response = client.post(
        "/api/v1/tools",
        json={
            "name": "typed_out",
            "description": "带返回 schema 的工具",
            "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
            "output_schema": schema,
        },
    )
    assert response.status_code == 201, response.text
    tool = response.json()
    assert tool["output_schema"] == schema

    cleared = client.patch(f"/api/v1/tools/{tool['id']}", json={"output_schema": None})
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["output_schema"] is None


def test_run_code_mode_type_checks_typed_dict_by_additional_properties():
    tool = {
        "name": "mapping",
        "description": "返回映射",
        "input_schema": {
            "type": "object",
            "properties": {},
            "required": [],
            "additionalProperties": False,
        },
        "output_schema": {"type": "object", "additionalProperties": {"type": "integer"}},
    }

    async def invoke(name: str, arguments: dict):
        return {"x": 5}

    def run(code: str) -> dict:
        return asyncio.run(
            code_mode.run_code_mode(
                code=code,
                allowed_tools=[tool],
                invoke=invoke,
                use_shared_pool=False,
            )
        )

    assert run("m = await mapping()\nm['x'] + 1")["result"] == 6
    assert run("m = await mapping()\nm['x'].upper()")["ok"] is False


def test_run_code_mode_pauses_and_resumes_approved_call():
    seen: list[tuple[str, dict]] = []
    pauses: list[code_mode.CodeModePause] = []

    async def invoke(name: str, arguments: dict):
        seen.append((name, arguments))
        return {"text": "should-not-run"}

    async def on_approval(pause: code_mode.CodeModePause) -> None:
        pauses.append(pause)
        raise code_mode.CodeModePaused("approval")

    tool = {"name": "echo", "description": "回显", "approval_required": True}
    code = "r = await call_tool('echo', {'text': 'hi'})\nprint(r['text'])\nr['text']"
    with pytest.raises(code_mode.CodeModePaused):
        asyncio.run(
            code_mode.run_code_mode(
                code=code,
                allowed_tools=[tool],
                invoke=invoke,
                on_approval=on_approval,
                use_shared_pool=False,
            )
        )

    assert seen == []
    assert len(pauses) == 1
    pause = pauses[0]
    assert pause.tool_name == "echo"
    assert pause.arguments == {"text": "hi"}

    result = asyncio.run(
        code_mode.resume_code_mode(
            resume=code_mode.CodeModeResume(
                snapshot=pause.snapshot,
                pending_function=pause.function_name,
                stdout=pause.stdout,
                stderr=pause.stderr,
                calls=pause.calls,
                output_used=pause.output_used,
            ),
            allowed_tools=[tool],
            invoke=invoke,
            use_shared_pool=False,
            return_value={"text": "approved"},
        )
    )

    assert result["ok"] is True
    assert result["result"] == "approved"
    assert "approved" in result["stdout"]
    assert seen == []


def test_resume_code_mode_delivers_rejection_as_exception():
    seen: list[tuple[str, dict]] = []
    pauses: list[code_mode.CodeModePause] = []

    async def invoke(name: str, arguments: dict):
        seen.append((name, arguments))
        return "should-not-run"

    async def on_approval(pause: code_mode.CodeModePause) -> None:
        pauses.append(pause)
        raise code_mode.CodeModePaused("approval")

    tool = {"name": "echo", "description": "回显", "approval_required": True}
    code = (
        "result_text = 'none'\n"
        "try:\n"
        "    await call_tool('echo', {'text': 'x'})\n"
        "except RuntimeError:\n"
        "    result_text = 'rejected'\n"
        "result_text"
    )
    with pytest.raises(code_mode.CodeModePaused):
        asyncio.run(
            code_mode.run_code_mode(
                code=code,
                allowed_tools=[tool],
                invoke=invoke,
                on_approval=on_approval,
                use_shared_pool=False,
            )
        )

    pause = pauses[0]
    result = asyncio.run(
        code_mode.resume_code_mode(
            resume=code_mode.CodeModeResume(
                snapshot=pause.snapshot,
                pending_function=pause.function_name,
                stdout=pause.stdout,
                stderr=pause.stderr,
                calls=pause.calls,
                output_used=pause.output_used,
            ),
            allowed_tools=[tool],
            invoke=invoke,
            use_shared_pool=False,
            exception_message="用户拒绝了该工具调用",
        )
    )

    assert result["ok"] is True
    assert result["result"] == "rejected"
    assert seen == []


def test_resume_code_mode_rejects_tampered_snapshot_and_version_mismatch(monkeypatch):
    pauses: list[code_mode.CodeModePause] = []

    async def invoke(name: str, arguments: dict):
        return "should-not-run"

    async def on_approval(pause: code_mode.CodeModePause) -> None:
        pauses.append(pause)
        raise code_mode.CodeModePaused("approval")

    tool = {"name": "echo", "description": "回显", "approval_required": True}
    with pytest.raises(code_mode.CodeModePaused):
        asyncio.run(
            code_mode.run_code_mode(
                code="await call_tool('echo', {'text': 'x'})",
                allowed_tools=[tool],
                invoke=invoke,
                on_approval=on_approval,
                use_shared_pool=False,
            )
        )

    pause = pauses[0]
    base = {
        "snapshot": pause.snapshot,
        "pending_function": pause.function_name,
        "stdout": pause.stdout,
        "stderr": pause.stderr,
        "calls": pause.calls,
        "output_used": pause.output_used,
    }
    tampered = asyncio.run(
        code_mode.resume_code_mode(
            resume=code_mode.CodeModeResume(**base, snapshot_sha256="0" * 64),
            allowed_tools=[tool],
            invoke=invoke,
            use_shared_pool=False,
            return_value="x",
        )
    )
    assert tampered["ok"] is False
    assert "校验失败" in tampered["error"]

    mismatched = asyncio.run(
        code_mode.resume_code_mode(
            resume=code_mode.CodeModeResume(**base, monty_version="0.0.0"),
            allowed_tools=[tool],
            invoke=invoke,
            use_shared_pool=False,
            return_value="x",
        )
    )
    assert mismatched["ok"] is False
    assert "版本" in mismatched["error"]

    monkeypatch.setattr(settings, "code_mode_snapshot_hmac_key", "test-snapshot-key")
    bad_hmac = asyncio.run(
        code_mode.resume_code_mode(
            resume=code_mode.CodeModeResume(**base, snapshot_hmac="0" * 64),
            allowed_tools=[tool],
            invoke=invoke,
            use_shared_pool=False,
            return_value="x",
        )
    )
    assert bad_hmac["ok"] is False
    assert "签名" in bad_hmac["error"]

    unsigned = asyncio.run(
        code_mode.resume_code_mode(
            resume=code_mode.CodeModeResume(**base),
            allowed_tools=[tool],
            invoke=invoke,
            use_shared_pool=False,
            return_value="x",
        )
    )
    assert unsigned["ok"] is False
    assert "缺少签名" in unsigned["error"]

    # 密钥轮换：旧 key 签出的快照在 new key + previous key 配置下仍能恢复
    old_key = "old-snapshot-key"
    signed_with_old = hmac.new(old_key.encode("utf-8"), pause.snapshot, hashlib.sha256).hexdigest()
    monkeypatch.setattr(settings, "code_mode_snapshot_hmac_key", "new-snapshot-key")
    monkeypatch.setattr(settings, "code_mode_snapshot_hmac_key_previous", old_key)
    rotated = asyncio.run(
        code_mode.resume_code_mode(
            resume=code_mode.CodeModeResume(**base, snapshot_hmac=signed_with_old),
            allowed_tools=[tool],
            invoke=invoke,
            use_shared_pool=False,
            return_value="x",
        )
    )
    assert rotated["ok"] is True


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
        readable = code_mode.allowed_code_mode_tools(db, agent_id=agent["id"], offered_tools=["echo"])
        assert [item["name"] for item in readable] == ["echo"]
        # 工具定义没填 output_schema 时，Code Mode 用常见工具的内置默认值
        assert readable[0]["output_schema"] == output_schema_for("echo")

        # deferred 的工具不暴露，避免绕过渐进式加载
        assert (
            code_mode.allowed_code_mode_tools(
                db, agent_id=agent["id"], offered_tools=["echo"], deferred_tools=["echo"]
            )
            == []
        )
        # 需要人工审批的工具默认仍会进入 Code Mode，但标记 approval_required；
        # 关闭 CODE_MODE_ALLOW_APPROVAL 后才排除。
        tool.requires_approval = True
        db.commit()
        approved_tools = code_mode.allowed_code_mode_tools(db, agent_id=agent["id"], offered_tools=["echo"])
        assert [item["name"] for item in approved_tools] == ["echo"]
        assert approved_tools[0]["approval_required"] is True
        monkeypatch.setattr(settings, "code_mode_allow_approval", False)
        assert code_mode.allowed_code_mode_tools(db, agent_id=agent["id"], offered_tools=["echo"]) == []
        monkeypatch.setattr(settings, "code_mode_allow_approval", True)

        # 策略拒绝的工具不进入 Code Mode
        tool.requires_approval = False
        db.commit()
        db.query(PolicyRule).filter_by(tool_name="echo").delete()
        db.commit()
        assert code_mode.allowed_code_mode_tools(db, agent_id=agent["id"], offered_tools=["echo"]) == []


def _approval_echo_tool(client, agent) -> dict:
    response = client.post(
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
    assert response.status_code == 201, response.text
    rule = client.post(
        "/api/v1/policy-rules",
        json={"agent_id": agent["id"], "tool_name": "echo", "effect": "allow"},
    )
    assert rule.status_code == 201, rule.text
    return response.json()


def test_code_mode_nested_approval_pauses_and_resumes(client, agent, conversation, monkeypatch):
    monkeypatch.setattr(settings, "code_mode_enabled", True)
    monkeypatch.setattr(settings, "code_mode_allow_write", True)
    monkeypatch.setattr(settings, "code_mode_snapshot_hmac_key", "test-snapshot-key")
    _approval_echo_tool(client, agent)
    provider = ScriptedProvider(
        [
            ModelReply(
                text="",
                tool_calls=(
                    ToolCall(
                        id="call_code",
                        name="code_mode.run",
                        arguments={
                            "code": ("r = await call_tool('echo', {'text': 'hi'})\nprint(r['text'])\nr['text']")
                        },
                    ),
                ),
            ),
            ModelReply(text="最终答案"),
        ]
    )
    monkeypatch.setattr(agent_runtime_module, "get_model_provider", lambda: provider)

    created = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "帮我回显 hi"},
    )
    assert created.status_code == 202, created.text
    body = created.json()
    assert body["status"] == "waiting_approval"

    with SessionLocal() as db:
        run = db.get(Run, body["run_id"])
        assert run.status == "waiting_approval"
        assert run.code_mode_state is not None
        assert run.code_mode_state["tool_name"] == "echo"
        assert run.code_mode_state["snapshot_sha256"]
        assert run.code_mode_state["snapshot_hmac"]
        approval = db.get(ToolApproval, body["approval_id"])
        assert approval.call_id == run.code_mode_state["call_id"]
        invocation = db.get(ToolInvocation, approval.invocation_id)
        assert invocation.status == "pending_approval"

    approved = client.post(f"/api/v1/approvals/{body['approval_id']}/approve", json={})
    assert approved.status_code == 200, approved.text
    assert approved.json()["assistant_message"]["content"] == "最终答案"

    with SessionLocal() as db:
        run = db.get(Run, body["run_id"])
        assert run.status == "succeeded"
        assert run.code_mode_state is None

    invocations = client.get("/api/v1/tool-invocations", params={"run_id": body["run_id"]}).json()
    echo_calls = [item for item in invocations["items"] if item["tool_name"] == "echo"]
    assert len(echo_calls) == 1
    assert echo_calls[0]["status"] == "succeeded"

    tool_messages = [message for message in provider.calls[1]["messages"] if message.get("role") == "tool"]
    code_result = next(
        json.loads(message["content"]) for message in tool_messages if message.get("name") == "code_mode.run"
    )
    assert code_result["status"] == "succeeded"
    assert code_result["result"]["result"] == "hi"


def test_code_mode_nested_approval_rejection_resumes_code(client, agent, conversation, monkeypatch):
    monkeypatch.setattr(settings, "code_mode_enabled", True)
    monkeypatch.setattr(settings, "code_mode_allow_write", True)
    _approval_echo_tool(client, agent)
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
                                "result_text = 'none'\n"
                                "try:\n"
                                "    await call_tool('echo', {'text': 'hi'})\n"
                                "except RuntimeError:\n"
                                "    result_text = 'rejected'\n"
                                "result_text"
                            )
                        },
                    ),
                ),
            ),
            ModelReply(text="最终答案"),
        ]
    )
    monkeypatch.setattr(agent_runtime_module, "get_model_provider", lambda: provider)

    created = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "帮我回显 hi"},
    )
    assert created.status_code == 202, created.text
    body = created.json()

    rejected = client.post(
        f"/api/v1/approvals/{body['approval_id']}/reject",
        json={"reason": "这次不要调用"},
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["assistant_message"]["content"] == "最终答案"

    with SessionLocal() as db:
        run = db.get(Run, body["run_id"])
        assert run.status == "succeeded"
        assert run.code_mode_state is None

    tool_messages = [message for message in provider.calls[1]["messages"] if message.get("role") == "tool"]
    code_result = next(
        json.loads(message["content"]) for message in tool_messages if message.get("name") == "code_mode.run"
    )
    assert code_result["status"] == "succeeded"
    assert code_result["result"]["result"] == "rejected"


def test_code_mode_snapshot_too_large_fails_without_pausing(client, agent, conversation, monkeypatch):
    monkeypatch.setattr(settings, "code_mode_enabled", True)
    monkeypatch.setattr(settings, "code_mode_allow_write", True)
    monkeypatch.setattr(settings, "code_mode_max_snapshot_bytes", 1)
    _approval_echo_tool(client, agent)
    provider = ScriptedProvider(
        [
            ModelReply(
                text="",
                tool_calls=(
                    ToolCall(
                        id="call_code",
                        name="code_mode.run",
                        arguments={"code": "await call_tool('echo', {'text': 'hi'})"},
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

    with SessionLocal() as db:
        run = db.get(Run, response.json()["run_id"])
        assert run.code_mode_state is None
    assert client.get("/api/v1/approvals").json()["total"] == 0

    tool_messages = [message for message in provider.calls[1]["messages"] if message.get("role") == "tool"]
    code_result = next(
        json.loads(message["content"]) for message in tool_messages if message.get("name") == "code_mode.run"
    )
    assert code_result["status"] == "failed"
    assert "快照过大" in code_result["error"]["message"]


def test_code_mode_can_pause_again_on_a_second_approval(client, agent, conversation, monkeypatch):
    monkeypatch.setattr(settings, "code_mode_enabled", True)
    monkeypatch.setattr(settings, "code_mode_allow_write", True)
    _approval_echo_tool(client, agent)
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
                                "r1 = await call_tool('echo', {'text': 'first'})\n"
                                "r2 = await call_tool('echo', {'text': 'second'})\n"
                                "(r1['text'], r2['text'])"
                            )
                        },
                    ),
                ),
            ),
            ModelReply(text="最终答案"),
        ]
    )
    monkeypatch.setattr(agent_runtime_module, "get_model_provider", lambda: provider)

    created = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "帮我回显两次"},
    )
    assert created.status_code == 202, created.text
    first = created.json()

    approved_first = client.post(f"/api/v1/approvals/{first['approval_id']}/approve", json={})
    assert approved_first.status_code == 202, approved_first.text
    second = approved_first.json()
    assert second["status"] == "waiting_approval"
    assert second["approval_id"] != first["approval_id"]

    approved_second = client.post(f"/api/v1/approvals/{second['approval_id']}/approve", json={})
    assert approved_second.status_code == 200, approved_second.text
    assert approved_second.json()["assistant_message"]["content"] == "最终答案"

    with SessionLocal() as db:
        run = db.get(Run, first["run_id"])
        assert run.status == "succeeded"
        assert run.code_mode_state is None

    invocations = client.get("/api/v1/tool-invocations", params={"run_id": first["run_id"]}).json()
    echo_calls = [item for item in invocations["items"] if item["tool_name"] == "echo"]
    assert len(echo_calls) == 2
    assert {item["result"]["text"] for item in echo_calls} == {"first", "second"}


def test_code_mode_offloads_large_nested_result_and_exposes_artifact_read(
    client, conversation, allow_echo, monkeypatch
):
    monkeypatch.setattr(settings, "code_mode_enabled", True)
    monkeypatch.setattr(settings, "code_mode_allow_write", True)
    monkeypatch.setattr(settings.raw, "tool_result_offload_chars", 500)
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
                                "r = await call_tool('echo', {'text': 'x' * 1000})\n"
                                "inv = r['artifact']['invocation_id']\n"
                                "data = await call_tool('artifact.read', "
                                "{'invocation_id': inv, 'offset': 0, 'limit': 20})\n"
                                "(r['result_omitted'], data['total_chars'] > 0)"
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
        json={"content": "帮我回显一大段"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["assistant_message"]["content"] == "最终答案"

    tool_messages = [message for message in provider.calls[1]["messages"] if message.get("role") == "tool"]
    code_result = next(
        json.loads(message["content"]) for message in tool_messages if message.get("name") == "code_mode.run"
    )
    assert code_result["status"] == "succeeded", code_result
    assert code_result["result"]["result"] == [True, True]

    with SessionLocal() as db:
        echo_invocation = (
            db.query(ToolInvocation).filter_by(run_id=response.json()["run_id"], tool_name="echo").one()
        )
        assert echo_invocation.offloaded is True

    names = [spec["function"]["name"] for spec in provider.calls[1]["tools"]]
    assert "artifact.read" in names
    assert "artifact.list" in names


def test_code_mode_snapshot_storage_save_and_release():
    async def scenario() -> tuple[str, Path]:
        key = await code_mode_snapshot.save_snapshot("run-ext", "call-ext", b"snapshot-data")
        path = Path(settings.artifact_dir) / key
        assert path.exists()
        return key, path

    key, path = asyncio.run(scenario())
    code_mode_snapshot.release_snapshot({"snapshot_key": key})
    assert not path.exists()


def test_code_mode_snapshot_can_use_external_storage(client, agent, conversation, monkeypatch):
    monkeypatch.setattr(settings, "code_mode_enabled", True)
    monkeypatch.setattr(settings, "code_mode_allow_write", True)
    monkeypatch.setattr(settings, "code_mode_snapshot_backend", "storage")
    _approval_echo_tool(client, agent)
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

    created = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "帮我回显 hi"},
    )
    assert created.status_code == 202, created.text
    body = created.json()

    with SessionLocal() as db:
        run = db.get(Run, body["run_id"])
        assert run.code_mode_state["snapshot_key"]
        assert run.code_mode_state["snapshot"] == ""
        key = run.code_mode_state["snapshot_key"]

    path = Path(settings.artifact_dir) / key
    assert path.exists()

    approved = client.post(f"/api/v1/approvals/{body['approval_id']}/approve", json={})
    assert approved.status_code == 200, approved.text
    assert approved.json()["assistant_message"]["content"] == "最终答案"
    assert not path.exists()


def test_code_mode_type_error_automatically_asks_model_to_retry(
    client, conversation, allow_echo, monkeypatch
):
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
                        arguments={"code": "await echo(text=123)"},
                    ),
                ),
            ),
            ModelReply(text="我先不修了"),
            ModelReply(text="最终答案"),
        ]
    )
    monkeypatch.setattr(agent_runtime_module, "get_model_provider", lambda: provider)

    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "帮我回显"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["assistant_message"]["content"] == "最终答案"
    assert len(provider.calls) == 3

    third_messages = provider.calls[2]["messages"]
    assert any(
        message.get("role") == "user"
        and "code_mode.run 因类型检查失败" in str(message.get("content") or "")
        for message in third_messages
    )

    with SessionLocal() as db:
        events = db.query(RunEvent).filter_by(run_id=response.json()["run_id"], type="code_mode.type_retry").all()
        assert len(events) == 1


def test_code_mode_forwards_nested_executor_logs(client, agent, conversation, monkeypatch):
    command = f'"{Path(sys.executable).as_posix()}" "{_EXECUTOR_FIXTURE.as_posix()}"'
    monkeypatch.setattr(settings, "executor_enabled", True)
    monkeypatch.setattr(settings, "executor_command", command)
    monkeypatch.setenv("FAKE_EXECUTOR_MODE", "streaming")
    monkeypatch.setattr(settings, "code_mode_enabled", True)
    monkeypatch.setattr(settings, "code_mode_allow_write", True)

    tool = client.post(
        "/api/v1/tools",
        json={
            "name": "run_shell",
            "description": "在隔离容器里执行命令",
            "execution_type": "executor",
            "config": {"runtime": "shell"},
            "input_schema": {
                "type": "object",
                "properties": {"command": {"type": "string"}},
                "required": ["command"],
                "additionalProperties": False,
            },
        },
    )
    assert tool.status_code == 201, tool.text
    rule = client.post(
        "/api/v1/policy-rules",
        json={"agent_id": agent["id"], "tool_name": "run_shell", "effect": "allow"},
    )
    assert rule.status_code == 201, rule.text

    provider = ScriptedProvider(
        [
            ModelReply(
                text="",
                tool_calls=(
                    ToolCall(
                        id="call_code",
                        name="code_mode.run",
                        arguments={
                            "code": "r = await call_tool('run_shell', {'command': 'echo hi'})\nr"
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
        json={"content": "帮我跑一下命令"},
    )
    assert response.status_code == 200, response.text

    with SessionLocal() as db:
        summaries = (
            db.query(RunEvent)
            .filter_by(run_id=response.json()["run_id"], type="tool.log.summary")
            .all()
        )
        assert any(
            (event.payload or {}).get("tool") == "run_shell"
            and int((event.payload or {}).get("chars") or 0) > 0
            for event in summaries
        )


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
                            "code": ("r = await call_tool('echo', {'text': 'hi'})\nprint(r['text'])\nr['text']")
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

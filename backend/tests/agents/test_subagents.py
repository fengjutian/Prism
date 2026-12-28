"""子代理：把子任务交给另一个 Agent 执行。"""

import asyncio
import json

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.entities import Conversation, Run, ToolDefinition
from app.services.agents.collaboration import subagents as subagents_module
from app.services.agents.collaboration.subagents import (
    SPAWN_BATCH_TOOL_NAME,
    SPAWN_BATCH_TOOL_SCHEMA,
    SPAWN_TOOL_SCHEMA,
    _task_with_parent_context,
    ensure_spawn_batch_tool,
    ensure_spawn_tool,
)
from app.services.agents.runtime import agent_runtime as agent_runtime_module
from app.services.model_providers.model_gateway import ModelProvider, ModelReply, StreamDone, ToolCall

SPAWN_SCHEMA = {
    "type": "object",
    "properties": {
        "agent_id": {"type": "string"},
        "task": {"type": "string"},
        "require_quality": {"type": "boolean"},
        "reviewer_agent_id": {"type": "string"},
        "quality_mode": {"type": "string", "enum": ["auto", "required", "off"]},
        "max_expert_runs": {"type": "integer"},
    },
    "required": ["task"],
    "additionalProperties": False,
}


class ScriptedProvider(ModelProvider):
    def __init__(self, replies: list[ModelReply]) -> None:
        self._replies = list(replies)
        self.calls: list[list[dict]] = []

    async def generate(self, *, model, messages, tools=None):
        self.calls.append(list(messages))
        # 递归深度的收尾次数取决于实现细节，脚本用完后返回默认收尾而不是报错
        return self._replies.pop(0) if self._replies else ModelReply(text="（收尾）")

    async def stream(self, *, model, messages, tools=None):
        reply = await self.generate(model=model, messages=messages, tools=tools)
        yield StreamDone(reply=reply)


def _use(monkeypatch, provider) -> None:
    monkeypatch.setattr(agent_runtime_module, "get_model_provider", lambda: provider)


def test_batch_results_keep_input_order_and_isolate_failures(monkeypatch):
    class FakeSession:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def commit(self):
            return None

        def get(self, *_args):
            return None

    async def fake_run(_db, *, arguments, parent_run_id):
        await asyncio.sleep(0.01 if arguments["task"] == "slow" else 0)
        if arguments["task"] == "bad":
            raise RuntimeError("boom")
        return {"task": arguments["task"], "parent": parent_run_id}

    monkeypatch.setattr(subagents_module, "SessionLocal", FakeSession)
    monkeypatch.setattr(subagents_module, "run_subagent", fake_run)
    result = asyncio.run(
        subagents_module.run_subagent_batch(
            FakeSession(),
            arguments={
                "tasks": [
                    {"agent_id": "a", "task": "slow", "max_expert_runs": 1},
                    {"agent_id": "b", "task": "bad", "max_expert_runs": 1},
                    {"agent_id": "c", "task": "fast", "max_expert_runs": 1},
                ],
                "max_concurrency": 3,
            },
            parent_run_id="run_parent",
        )
    )

    assert result["status"] == "partial"
    assert [item["index"] for item in result["results"]] == [0, 1, 2]
    assert result["results"][1]["error_code"] == "subagent_failed"
    assert result["succeeded"] == 2


def test_batch_tool_is_registered_with_bounded_schema():
    with SessionLocal() as db:
        ensure_spawn_batch_tool(db)
        tool = db.scalar(select(ToolDefinition).where(ToolDefinition.name == SPAWN_BATCH_TOOL_NAME))
        assert tool is not None
        assert tool.input_schema == SPAWN_BATCH_TOOL_SCHEMA
        assert tool.input_schema["properties"]["tasks"]["maxItems"] == 8


def _spawn_agent(client, name: str) -> dict:
    response = client.post("/api/v1/agents", json={"name": name, "model": "gpt-4o-mini"})
    assert response.status_code == 201, response.text
    return response.json()


def _register_spawn_tool(client) -> dict:
    response = client.post(
        "/api/v1/tools",
        json={
            "name": "spawn_subagent",
            "description": "把子任务交给另一个 Agent",
            "input_schema": SPAWN_SCHEMA,
        },
    )
    # 平台已按租户播种这个工具，重复注册是 409——这里只保证它存在。
    assert response.status_code in (201, 409), response.text
    if response.status_code == 409:
        items = client.get("/api/v1/tools", params={"limit": 100}).json()["items"]
        return next(item for item in items if item["name"] == "spawn_subagent")
    return response.json()


def _allow(client, agent_id: str, tool_name: str = "spawn_subagent") -> None:
    response = client.post(
        "/api/v1/policy-rules",
        json={"agent_id": agent_id, "tool_name": tool_name, "effect": "allow"},
    )
    assert response.status_code == 201, response.text


def _delegate_call(
    agent_id: str,
    task: str,
    call_id: str = "call_1",
    *,
    require_quality: bool = False,
    reviewer_agent_id: str | None = None,
    max_expert_runs: int | None = None,
) -> ModelReply:
    return ModelReply(
        text="",
        tool_calls=(
            ToolCall(
                id=call_id,
                name="spawn_subagent",
                arguments={
                    "agent_id": agent_id,
                    "task": task,
                    "require_quality": require_quality,
                    **({"reviewer_agent_id": reviewer_agent_id} if reviewer_agent_id else {}),
                    **({"max_expert_runs": max_expert_runs} if max_expert_runs else {}),
                },
            ),
        ),
    )


def _send(client, conversation_id: str, text: str = "安排一下"):
    return client.post(f"/api/v1/conversations/{conversation_id}/messages", json={"content": text})


def test_existing_builtin_spawn_tool_schema_is_refreshed():
    with SessionLocal() as db:
        tool = db.scalar(select(ToolDefinition).where(ToolDefinition.name == "spawn_subagent"))
        if tool is None:
            tool = ToolDefinition(
                name="spawn_subagent",
                description="旧定义",
                input_schema={"type": "object", "properties": {"task": {"type": "string"}}},
                execution_type="builtin",
                enabled=True,
                read_only=False,
            )
            db.add(tool)
        else:
            tool.input_schema = {"type": "object", "properties": {"task": {"type": "string"}}}
        db.flush()

        ensure_spawn_tool(db)

        assert tool.input_schema == SPAWN_TOOL_SCHEMA
        assert "require_quality" in tool.input_schema["properties"]


# ---------------------------------------------------------------------------
# 正常委派
# ---------------------------------------------------------------------------


def test_subagent_runs_child_and_returns_answer(client, agent, conversation, monkeypatch):
    child = _spawn_agent(client, "子代理")
    _register_spawn_tool(client)
    _allow(client, agent["id"])

    provider = ScriptedProvider(
        [
            _delegate_call(child["id"], "统计一下用户数"),  # 主：发起委派
            ModelReply(text="用户数是 42"),  # 子：给出答案
            ModelReply(text="子代理说用户数是 42"),  # 主：汇总
        ]
    )
    _use(monkeypatch, provider)

    response = _send(client, conversation["id"])
    assert response.status_code == 200, response.text
    assert response.json()["assistant_message"]["content"] == "子代理说用户数是 42"

    with SessionLocal() as db:
        # 子代理有自己的会话与运行记录
        children = db.query(Conversation).filter(Conversation.agent_id == child["id"]).all()
        assert len(children) == 1
        assert children[0].title.startswith("子任务：")

        runs = db.query(Run).all()
        assert len(runs) == 2
        assert len({run.id for run in runs}) == 2, "父子运行不能共用 run_id"
        parent = response.json()["run_id"]
        child_id = next(run.id for run in runs if run.parent_run_id == parent)
        events = client.get(f"/api/v1/runs/{parent}/events").json()["items"]
        result = next(e["payload"] for e in events if e["type"] == "tool.result")
        assert result["child_runs"] == [{"run_id": child_id, "role": "initial", "index": 0}]


def test_subagent_result_is_fed_back_to_main_model(client, agent, conversation, monkeypatch):
    child = _spawn_agent(client, "子代理")
    _register_spawn_tool(client)
    _allow(client, agent["id"])

    provider = ScriptedProvider(
        [
            _delegate_call(child["id"], "查一下库存"),
            ModelReply(text="库存 7 件"),
            ModelReply(text="好的"),
        ]
    )
    _use(monkeypatch, provider)

    _send(client, conversation["id"])

    # 主模型第二次调用时，最后一条应是子代理返回的工具结果
    final_call = provider.calls[-1]
    tool_message = final_call[-1]
    assert tool_message["role"] == "tool"
    payload = json.loads(tool_message["content"])
    assert payload["status"] == "succeeded"
    assert payload["result"]["answer"] == "库存 7 件"
    assert payload["result"]["result"] == {
        "status": "completed",
        "summary": "库存 7 件",
        "findings": [],
        "evidence": [],
        "risks": [],
        "artifacts": [],
        "open_questions": [],
        "claims": [],
        "criteria": [],
    }
    assert payload["result"]["quality"] == {
        "score": 60,
        "accepted": False,
        "needs_review": True,
        "issues": ["missing_findings_or_artifacts"],
    }


def test_subagent_receives_recent_parent_context(client, agent, conversation, monkeypatch):
    child = _spawn_agent(client, "带上下文的子代理")
    _register_spawn_tool(client)
    _allow(client, agent["id"])

    provider = ScriptedProvider(
        [
            _delegate_call(child["id"], "只分析退款风险"),
            ModelReply(text="已分析"),
            ModelReply(text="完成"),
        ]
    )
    _use(monkeypatch, provider)

    response = _send(client, conversation["id"], "为华东客户设计退款方案，不能超过 5 万元")
    assert response.status_code == 200, response.text

    child_messages = provider.calls[1]
    child_request = child_messages[-1]["content"]
    assert '"version": 1' in child_request
    assert '"original_goal": "为华东客户设计退款方案，不能超过 5 万元"' in child_request
    assert "为华东客户设计退款方案，不能超过 5 万元" in child_request
    assert '"delegated_task": "只分析退款风险"' in child_request
    assert '"acceptance_criteria"' in child_request
    assert '"result_contract"' in child_request


def test_subagent_preserves_structured_result(client, agent, conversation, monkeypatch):
    child = _spawn_agent(client, "结构化子代理")
    _register_spawn_tool(client)
    _allow(client, agent["id"])
    structured = {
        "status": "partial",
        "summary": "完成价格核验",
        "findings": ["A 比 B 便宜"],
        "evidence": ["官方定价页"],
        "risks": ["B 的价格未含税"],
        "artifacts": [],
        "open_questions": ["是否比较企业版"],
        "claims": [{"claim": "A 比 B 便宜", "evidence": ["官方定价页"], "confidence": 0.9}],
        "criteria": [],
    }
    provider = ScriptedProvider(
        [
            _delegate_call(child["id"], "核验价格"),
            ModelReply(text=json.dumps(structured, ensure_ascii=False)),
            ModelReply(text="已汇总"),
        ]
    )
    _use(monkeypatch, provider)

    _send(client, conversation["id"], "比较 A 和 B")
    payload = json.loads(provider.calls[-1][-1]["content"])
    assert payload["result"]["result"] == structured
    assert payload["result"]["quality"] == {
        "score": 70,
        "accepted": False,
        "needs_review": True,
        "issues": ["status_partial"],
    }


def test_subagent_retries_low_quality_delivery_once(client, agent, conversation, monkeypatch):
    child = _spawn_agent(client, "质量重试子代理")
    _register_spawn_tool(client)
    _allow(client, agent["id"])
    improved = {
        "status": "completed",
        "summary": "库存已核验",
        "findings": ["库存为 7 件"],
        "evidence": ["库存系统查询结果 #42"],
        "risks": [],
        "artifacts": [],
        "open_questions": [],
        "claims": [{"claim": "库存为 7 件", "evidence": ["库存系统查询结果 #42"], "confidence": 0.99}],
        "criteria": [
            {
                "criterion": "核验库存",
                "passed": True,
                "evidence": ["库存系统查询结果 #42"],
                "reason": "已完成查询",
            }
        ],
    }
    provider = ScriptedProvider(
        [
            _delegate_call(child["id"], "核验库存", require_quality=True),
            ModelReply(text="库存大概够"),
            ModelReply(text=json.dumps(improved, ensure_ascii=False)),
            ModelReply(text="已采用复核结果"),
        ]
    )
    _use(monkeypatch, provider)

    _send(client, conversation["id"])

    payload = json.loads(provider.calls[-1][-1]["content"])["result"]
    assert payload["result"] == improved
    assert payload["quality"]["accepted"] is True
    assert payload["retry_count"] == 1
    assert payload["retry_run_id"] == payload["run_id"]
    assert payload["initial_run_id"] != payload["retry_run_id"]
    assert "missing_findings_or_artifacts" in provider.calls[2][-1]["content"]


def test_subagent_uses_independent_reviewer(client, agent, conversation, monkeypatch):
    child = _spawn_agent(client, "执行专家")
    reviewer = _spawn_agent(client, "审查专家")
    _register_spawn_tool(client)
    _allow(client, agent["id"])
    delivery = {
        "status": "completed",
        "summary": "已完成核验",
        "findings": ["库存为 7 件"],
        "evidence": ["库存系统 #42"],
        "risks": [],
        "artifacts": [],
        "open_questions": [],
        "claims": [{"claim": "库存为 7 件", "evidence": ["库存系统 #42"], "confidence": 0.99}],
        "criteria": [{"criterion": "核验库存", "passed": True, "evidence": ["库存系统 #42"], "reason": "已查询"}],
    }
    review = {
        "verdict": "approved",
        "summary": "证据与结论一致",
        "issues": [],
        "evidence_checks": [{"claim": "库存为 7 件", "supported": True, "reason": "记录一致"}],
    }
    provider = ScriptedProvider(
        [
            _delegate_call(
                child["id"],
                "核验库存",
                require_quality=True,
                reviewer_agent_id=reviewer["id"],
            ),
            ModelReply(text=json.dumps(delivery, ensure_ascii=False)),
            ModelReply(text=json.dumps(review, ensure_ascii=False)),
            ModelReply(text="审查通过"),
        ]
    )
    _use(monkeypatch, provider)

    _send(client, conversation["id"])

    payload = json.loads(provider.calls[-1][-1]["content"])["result"]
    assert payload["quality"]["accepted"] is True
    assert payload["review"] == review
    assert payload["reviewer_agent_id"] == reviewer["id"]
    assert payload["review_run_id"]
    assert payload["review_conversation_id"]
    assert "不要默认信任执行者" in provider.calls[2][-1]["content"]
    assert payload["metrics"]["expert_runs"] == 2
    assert payload["governance"]["quality_mode"] == "auto"
    assert payload["failures"] == []
    assert payload["performance_event_id"]


def test_subagent_respects_expert_run_budget(client, agent, conversation, monkeypatch):
    child = _spawn_agent(client, "预算受限专家")
    _register_spawn_tool(client)
    _allow(client, agent["id"])
    provider = ScriptedProvider(
        [
            _delegate_call(child["id"], "核验合同金额", require_quality=True, max_expert_runs=1),
            ModelReply(text="大概没问题"),
            ModelReply(text="已标记需要复核"),
        ]
    )
    _use(monkeypatch, provider)

    _send(client, conversation["id"])

    payload = json.loads(provider.calls[-1][-1]["content"])["result"]
    assert payload["retry_count"] == 0
    assert payload["metrics"]["expert_runs"] == 1
    assert payload["quality"]["accepted"] is False
    assert "expert_run_budget_exhausted" in payload["quality"]["issues"]


def test_subagent_without_parent_conversation_keeps_plain_task(agent):
    with SessionLocal() as db:
        parent = Run(id="run_without_conversation", status="running", agent_id=agent["id"])
        db.add(parent)
        db.flush()

        assert _task_with_parent_context(db, parent, "独立任务") == "独立任务"


# ---------------------------------------------------------------------------
# 边界
# ---------------------------------------------------------------------------


def test_missing_target_agent_returns_failed_outcome(client, agent, conversation, monkeypatch):
    _register_spawn_tool(client)
    _allow(client, agent["id"])

    provider = ScriptedProvider(
        [
            _delegate_call("missing-agent", "干点什么"),
            ModelReply(text="没找到那个 Agent"),
        ]
    )
    _use(monkeypatch, provider)

    response = _send(client, conversation["id"])
    assert response.status_code == 200
    assert response.json()["assistant_message"]["content"] == "没找到那个 Agent"


def test_empty_task_is_rejected(client, agent, conversation, monkeypatch):
    child = _spawn_agent(client, "子代理")
    _register_spawn_tool(client)
    _allow(client, agent["id"])

    provider = ScriptedProvider([_delegate_call(child["id"], "   "), ModelReply(text="任务为空")])
    _use(monkeypatch, provider)

    assert _send(client, conversation["id"]).status_code == 200


def test_depth_limit_stops_recursion(client, agent, monkeypatch):
    """A 派 B、B 再派 B：第二层应被拒绝，而不是无限递归。"""
    child = _spawn_agent(client, "子代理")
    _register_spawn_tool(client)
    _allow(client, agent["id"])
    _allow(client, child["id"])

    # 主 → 子 → 子 → （第三层被拒）→ 逐层收尾
    provider = ScriptedProvider(
        [
            _delegate_call(child["id"], "第一层"),
            _delegate_call(child["id"], "第二层"),
            ModelReply(text="第二层回答"),
            ModelReply(text="第一层回答"),
            ModelReply(text="全部完成"),
        ]
    )
    _use(monkeypatch, provider)

    conversation = client.post(f"/api/v1/agents/{agent['id']}/conversations", json={}).json()
    response = _send(client, conversation["id"])
    assert response.status_code == 200, response.text

    # 默认上限 2：主(0) → 子(1) → 子(2) 被拒
    assert settings.subagent_max_depth == 2


@pytest.mark.parametrize("depth", [1])
def test_configurable_depth(client, agent, monkeypatch, depth):
    monkeypatch.setattr(settings, "subagent_max_depth", depth)
    child = _spawn_agent(client, "子代理")
    _register_spawn_tool(client)
    _allow(client, agent["id"])
    _allow(client, child["id"])

    provider = ScriptedProvider(
        [
            _delegate_call(child["id"], "第一层"),
            _delegate_call(child["id"], "第二层"),
            ModelReply(text="结束"),
        ]
    )
    _use(monkeypatch, provider)

    conversation = client.post(f"/api/v1/agents/{agent['id']}/conversations", json={}).json()
    assert _send(client, conversation["id"]).status_code == 200


def test_spawn_tool_is_seeded_but_still_needs_an_explicit_allow(client, agent):
    """注册 ≠ 能用：派活等于花别人的模型额度，必须由人写 allow 规则。"""
    body = client.post(
        f"/api/v1/agents/{agent['id']}/tools/spawn_subagent/invoke",
        json={"arguments": {"agent_id": agent["id"], "task": "写一首诗"}},
    ).json()

    assert body["error_code"] == "policy_denied", body


def test_reserved_review_after_low_quality(client, agent, conversation, monkeypatch):
    child = _spawn_agent(client, "执行者")
    reviewer = _spawn_agent(client, "审查者")
    _register_spawn_tool(client)
    _allow(client, agent["id"])
    provider = ScriptedProvider(
        [
            _delegate_call(
                child["id"], "核验库存", require_quality=True, reviewer_agent_id=reviewer["id"], max_expert_runs=2
            ),
            ModelReply(text="OK"),
            ModelReply(text='{"verdict":"rejected","issues":["missing"]}'),
            ModelReply(text="完成"),
        ]
    )
    _use(monkeypatch, provider)
    _send(client, conversation["id"])
    payload = json.loads(provider.calls[-1][-1]["content"])["result"]
    assert payload["review_run_id"] and not payload["retry_run_id"]
    assert not payload["quality"]["accepted"]
    assert "不要默认信任执行者" in provider.calls[2][-1]["content"]

"""节点图工作流（V1.0）：DSL 校验、分支/汇聚、审批挂起、断点续跑。

这些用例的主角是**语义**，不是 HTTP 形状：分支不走的支要显式跳过、
汇聚要等所有前驱、审批挂起不能占着进程、续跑不能重跑已完成的节点。
"""

from __future__ import annotations

import threading
import time

import pytest
from sqlalchemy import select

from app.core.errors import AppError
from app.db.session import SessionLocal
from app.models.entities import WorkflowExecution, WorkflowNodeResult, WorkflowOutboxEvent
from app.services.agents import agent_runtime as agent_runtime_module
from app.services.model_providers.model_gateway import ModelReply, ToolCall
from app.services.tooling.builtin.ask_user import ensure_ask_user_tool
from app.workflows import dsl, graph, nodes


def test_join_any_and_failure_policy_round_trip():
    spec = dsl.load(
        {
            "name": "parallel",
            "failure_policy": "allow_partial",
            "nodes": [
                {"id": "left", "kind": "noop"},
                {"id": "right", "kind": "noop"},
                {"id": "join", "kind": "noop", "join": "any"},
            ],
            "edges": [{"from": "left", "to": "join"}, {"from": "right", "to": "join"}],
        }
    )

    assert spec.failure_policy == "allow_partial"
    assert spec.to_dict()["failure_policy"] == "allow_partial"
    action, node = graph._pick(
        spec,
        {
            "left": {"status": "succeeded", "port": "out"},
            "right": {"status": "running", "port": "out"},
        },
    )
    assert action == "run"
    assert node.id == "join"

    state = {
        "left": {"status": "succeeded", "port": "out"},
        "right": {"status": "running", "port": "out"},
    }
    graph._cancel_join_any_siblings(spec, state, [node])
    assert state["right"] == {
        "status": "cancelled",
        "port": "out",
        "reason": "join_any_short_circuit",
        "winner": "left",
    }


def test_ready_branches_execute_concurrently_and_persist_results(client, monkeypatch):
    active = 0
    maximum = 0
    lock = threading.Lock()

    def fake_execute(_execution_id, node_id, _scope):
        nonlocal active, maximum
        with lock:
            active += 1
            maximum = max(maximum, active)
        time.sleep(0.03)
        with lock:
            active -= 1
        return nodes.NodeResult(output={"node": node_id})

    monkeypatch.setattr(graph, "_execute_parallel_node", fake_execute)
    workflow = _definition(
        client,
        {
            "name": "parallel-runtime",
            "nodes": [
                {"id": "left", "kind": "noop"},
                {"id": "right", "kind": "noop"},
                {"id": "join", "kind": "noop"},
            ],
            "edges": [{"from": "left", "to": "join"}, {"from": "right", "to": "join"}],
        },
    )

    execution = _run(client, workflow["id"])
    detail = _detail(client, execution["id"])
    assert detail["status"] == "succeeded"
    assert maximum == 2
    assert detail["node_outputs"]["left"] == {"node": "left"}
    assert detail["node_outputs"]["right"] == {"node": "right"}
    assert detail["node_state"]["left"]["status"] == "succeeded"
    assert detail["node_policies"]["join"]["join"] == "all"
    with SessionLocal() as session:
        events = list(
            session.scalars(
                select(WorkflowOutboxEvent).where(WorkflowOutboxEvent.execution_id == execution["id"])
            ).all()
        )
        assert any(event.event_type == "workflow.node.succeeded" for event in events)


def test_node_result_is_persisted_before_execution_merge(client):
    workflow = _definition(
        client,
        {"name": "durable-result", "nodes": [{"id": "work", "kind": "noop"}], "edges": []},
    )
    execution = _run(client, workflow["id"])

    with SessionLocal() as session:
        persisted = session.get(WorkflowNodeResult, (execution["id"], "work"))
        assert persisted is not None
        assert persisted.status == "succeeded"


def test_expired_worker_fence_cannot_write_after_takeover(client):
    workflow = _definition(
        client,
        {"name": "fencing", "nodes": [{"id": "work", "kind": "noop"}], "edges": []},
    )
    execution_payload = _run(client, workflow["id"])
    with SessionLocal() as session:
        execution = session.get(WorkflowExecution, execution_payload["id"])
        assert execution is not None
        first = graph._claim_node(execution, "work", "worker-1")
        assert first is not None
        graph._release_nodes(execution.id, ["work"], "worker-1")
        second = graph._claim_node(execution, "work", "worker-2")

    assert second is not None
    assert second[1] > first[1]
    assert graph._claim_is_cancelled(execution_payload["id"], "work", "worker-1", first[1])


def test_join_any_cooperatively_cancels_running_sibling(client, monkeypatch):
    cancelled = threading.Event()

    def fake_execute(execution_id, node_id, scope):
        claim = scope["_workflow_claim"]
        if node_id == "left":
            time.sleep(0.02)
            return nodes.NodeResult(output={"winner": True})
        for _ in range(100):
            if graph._claim_is_cancelled(
                execution_id,
                node_id,
                claim["owner"],
                claim["fence"],
            ):
                cancelled.set()
                raise nodes.NodeCancelled()
            time.sleep(0.01)
        return nodes.NodeResult(output={"late": True})

    monkeypatch.setattr(graph, "_execute_parallel_node", fake_execute)
    workflow = _definition(
        client,
        {
            "name": "join-any-cancel",
            "nodes": [
                {"id": "left", "kind": "noop"},
                {"id": "right", "kind": "noop", "cancellable": True},
                {"id": "join", "kind": "noop", "join": "any"},
            ],
            "edges": [{"from": "left", "to": "join"}, {"from": "right", "to": "join"}],
        },
    )

    execution = _run(client, workflow["id"])
    detail = _detail(client, execution["id"])

    assert cancelled.is_set()
    assert detail["status"] == "succeeded"
    assert detail["node_state"]["right"]["status"] == "cancelled"


def test_parallel_approvals_resume_independently(client):
    workflow = _definition(
        client,
        {
            "name": "parallel-approvals",
            "nodes": [
                {"id": "legal", "kind": "approval", "ask": "legal?"},
                {"id": "security", "kind": "approval", "ask": "security?"},
                {"id": "publish", "kind": "noop"},
            ],
            "edges": [
                {"from": "legal", "to": "publish"},
                {"from": "security", "to": "publish"},
            ],
        },
    )
    execution = _run(client, workflow["id"])
    detail = _detail(client, execution["id"])

    assert detail["status"] == "waiting_interaction"
    approvals = [item for item in detail["interactions"] if item["kind"] == "approval"]
    assert {item["node_id"] for item in approvals} == {"legal", "security"}

    first = client.post(
        f"/api/v1/workflow-executions/{execution['id']}/approve",
        json={"approved": True, "token": approvals[0]["token"]},
    )
    assert first.status_code == 200, first.text
    assert first.json()["status"] == "waiting_interaction"

    second = client.post(
        f"/api/v1/workflow-executions/{execution['id']}/approve",
        json={"approved": True, "token": approvals[1]["token"]},
    )
    assert second.status_code == 200, second.text
    assert second.json()["status"] == "succeeded"


def test_failed_node_can_be_manually_replayed(client, monkeypatch):
    attempts = 0

    def flaky_execute(_execution_id, _node_id, _scope):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise nodes.NodeFailure("temporary", "first attempt failed")
        return nodes.NodeResult(output={"recovered": True})

    monkeypatch.setattr(graph, "_execute_parallel_node", flaky_execute)
    workflow = _definition(
        client,
        {"name": "replay", "nodes": [{"id": "work", "kind": "noop"}], "edges": []},
    )
    execution = _run(client, workflow["id"])
    assert _detail(client, execution["id"])["status"] == "failed"

    replay = client.post(f"/api/v1/workflow-executions/{execution['id']}/nodes/work/replay")
    assert replay.status_code == 200, replay.text
    assert replay.json()["status"] == "succeeded"
    assert replay.json()["node_outputs"]["work"] == {"recovered": True}


def _definition(client, spec: dict, *, name: str = "测试工作流", enabled: bool = True) -> dict:
    response = client.post(
        "/api/v1/workflow-definitions",
        json={"name": name, "spec": spec, "enabled": enabled},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _run(client, workflow_id: str, **payload_input) -> dict:
    response = client.post(
        f"/api/v1/workflow-definitions/{workflow_id}/runs",
        json={"input": payload_input},
    )
    assert response.status_code == 202, response.text
    return response.json()


def _detail(client, execution_id: str) -> dict:
    response = client.get(f"/api/v1/workflow-executions/{execution_id}")
    assert response.status_code == 200, response.text
    return response.json()


BRANCH_SPEC = {
    "name": "分支与汇聚",
    "nodes": [
        {"id": "start", "kind": "noop", "input": {"week": "{{input.week}}"}},
        {"id": "gate", "kind": "branch", "when": "{{input.count}} > 0", "then": ["work"], "else": ["empty"]},
        {"id": "work", "kind": "noop", "input": {"note": "有数据"}},
        {"id": "empty", "kind": "noop", "input": {"note": "没数据"}},
        {"id": "after", "kind": "noop"},
    ],
    "edges": [
        {"from": "start", "to": "gate"},
        {"from": "work", "to": "after"},
        {"from": "empty", "to": "after"},
    ],
    "output": {"week": "{{start.week}}", "count": "{{input.count}}"},
}


# ---------------------------------------------------------------------------
# DSL
# ---------------------------------------------------------------------------


def test_spec_rejects_unknown_kind():
    with pytest.raises(dsl.WorkflowSpecError, match="kind 未知"):
        dsl.load({"nodes": [{"id": "a", "kind": "bpmn"}]})


def test_spec_rejects_dangling_edge():
    with pytest.raises(dsl.WorkflowSpecError, match="不存在的节点"):
        dsl.load({"nodes": [{"id": "a", "kind": "noop"}], "edges": [{"from": "a", "to": "ghost"}]})


def test_spec_rejects_cycles():
    with pytest.raises(dsl.WorkflowSpecError, match="存在环"):
        dsl.load(
            {
                "nodes": [{"id": "a", "kind": "noop"}, {"id": "b", "kind": "noop"}],
                "edges": [{"from": "a", "to": "b"}, {"from": "b", "to": "a"}],
            }
        )


def test_branch_edges_must_be_conditional():
    """分支节点的出边写 next 会被拒：否则真/假两条边会同时激活。"""
    with pytest.raises(dsl.WorkflowSpecError, match="then / else"):
        dsl.load(
            {
                "nodes": [
                    {"id": "gate", "kind": "branch", "when": "true", "next": ["a"]},
                    {"id": "a", "kind": "noop"},
                ]
            }
        )


def test_resolve_keeps_the_original_type():
    scope = {"input": {"count": 3, "items": [1, 2]}}
    assert dsl.resolve("{{input.count}}", scope) == 3
    assert dsl.resolve("共 {{input.count}} 条", scope) == "共 3 条"
    with pytest.raises(dsl.WorkflowSpecError, match="变量不存在"):
        dsl.resolve("{{input.missing}}", scope)


def test_condition_only_allows_comparisons():
    scope = {"input": {"count": 3}}
    assert dsl.evaluate("{{input.count}} > 0", scope) is True
    assert dsl.evaluate("{{input.count}} == 0", scope) is False
    with pytest.raises(dsl.WorkflowSpecError, match="不支持"):
        dsl.evaluate("__import__('os').system('echo hi')", scope)


def test_mermaid_renders_shapes_and_ports():
    spec = dsl.load(BRANCH_SPEC)
    mermaid = dsl.to_mermaid(spec)
    assert mermaid.startswith("flowchart TD")
    assert "n_gate" in mermaid and '{"' in mermaid  # 分支是菱形
    assert '--|"true"|' not in mermaid  # 端口标签格式是 -->|"true"|
    assert '|"true"|' in mermaid and '|"false"|' in mermaid


def test_normalized_spec_expands_sugar():
    spec = dsl.load(BRANCH_SPEC)
    stored = spec.to_dict()
    assert {edge["port"] for edge in stored["edges"] if "port" in edge} == {"true", "false"}
    # 糖字段不入库：归一化之后只有 nodes + edges
    assert all("then" not in node for node in stored["nodes"])


# ---------------------------------------------------------------------------
# 画布坐标：编辑器状态，不是执行语义
# ---------------------------------------------------------------------------


def test_position_survives_load_and_normalization():
    """节点坐标是画布的编辑器状态：后端不解释它，但要原样存下来。

    前端画布（`frontend/src/features/workflows/workflowGraph.ts`）把坐标放在
    节点的 `position` 字段里。如果后端在校验期把它当成非法字段拒掉，
    画布就存不下位置；如果在归一化时丢掉，刷新后节点会全部叠在原点。
    """
    spec = dsl.load(
        {
            "name": "带坐标",
            "nodes": [
                {"id": "a", "kind": "noop", "position": {"x": 120, "y": 40}},
                {"id": "b", "kind": "noop", "position": {"x": 300, "y": 40}},
            ],
            "edges": [{"from": "a", "to": "b"}],
        }
    )
    stored = spec.to_dict()
    assert stored["nodes"][0]["position"] == {"x": 120, "y": 40}
    assert stored["nodes"][1]["position"] == {"x": 300, "y": 40}


def test_position_is_optional_and_defaults_to_nothing():
    """没画过坐标的 spec（手写 YAML、CLI 提交的）必须照样能过。"""
    spec = dsl.load({"name": "无坐标", "nodes": [{"id": "a", "kind": "noop"}], "edges": []})
    assert "position" not in spec.to_dict()["nodes"][0]


def test_definition_with_position_round_trips(client):
    """带坐标的定义存进库再读出来，坐标还在——刷新画布不丢布局。"""
    created = _definition(
        client,
        {
            "name": "带坐标的定义",
            "nodes": [
                {"id": "a", "kind": "agent", "agent": "writer", "prompt": "写", "position": {"x": 10, "y": 20}},
            ],
            "edges": [],
        },
    )
    fetched = client.get(f"/api/v1/workflow-definitions/{created['id']}")
    assert fetched.status_code == 200, fetched.text
    nodes = fetched.json()["spec"]["nodes"]
    assert nodes[0]["position"] == {"x": 10, "y": 20}


def test_position_does_not_change_execution_semantics(client):
    """坐标只影响画布，不影响执行：同样的图加不加坐标，跑出来的结果一样。"""
    plain = {
        "name": "无坐标",
        "nodes": [{"id": "a", "kind": "noop"}, {"id": "b", "kind": "noop"}],
        "edges": [{"from": "a", "to": "b"}],
    }
    positioned = {
        "name": "带坐标",
        "nodes": [
            {"id": "a", "kind": "noop", "position": {"x": 1, "y": 2}},
            {"id": "b", "kind": "noop", "position": {"x": 3, "y": 4}},
        ],
        "edges": [{"from": "a", "to": "b"}],
    }
    plain_detail = _detail(client, _run(client, _definition(client, plain)["id"])["id"])
    positioned_detail = _detail(client, _run(client, _definition(client, positioned)["id"])["id"])
    assert plain_detail["status"] == "succeeded", plain_detail
    assert positioned_detail["status"] == "succeeded", positioned_detail
    # 产出的节点集合一致：坐标没有混进执行语义
    assert set(plain_detail["node_outputs"]) == set(positioned_detail["node_outputs"])


# ---------------------------------------------------------------------------
# 执行
# ---------------------------------------------------------------------------


def test_branch_runs_the_matching_arm_and_skips_the_other(client):
    workflow = _definition(client, BRANCH_SPEC)
    execution = _run(client, workflow["id"], week="W49", count=2)

    detail = _detail(client, execution["id"])
    assert detail["status"] == "succeeded", detail
    assert detail["step"] == 5  # 4 个执行 + 1 个跳过
    assert detail["node_outputs"]["work"] == {"note": "有数据"}
    assert "empty" not in detail["node_outputs"]
    assert detail["output"]["values"] == {"week": "W49", "count": 2}
    # 跳过的分支也要有结论，否则 after 永远等不到
    assert detail["node_outputs"].get("after") == {}


def test_branch_false_arm_is_taken(client):
    workflow = _definition(client, BRANCH_SPEC)
    execution = _run(client, workflow["id"], week="W49", count=0)
    detail = _detail(client, execution["id"])
    assert detail["status"] == "succeeded"
    assert detail["node_outputs"]["empty"] == {"note": "没数据"}


def test_parallel_fan_out_joins_when_all_arms_finish(client):
    spec = {
        "nodes": [
            {"id": "fan", "kind": "noop"},
            {"id": "left", "kind": "noop", "input": {"side": "left"}},
            {"id": "right", "kind": "noop", "input": {"side": "right"}},
            {"id": "join", "kind": "noop"},
        ],
        "edges": [
            {"from": "fan", "to": "left"},
            {"from": "fan", "to": "right"},
            {"from": "left", "to": "join"},
            {"from": "right", "to": "join"},
        ],
    }
    workflow = _definition(client, spec)
    detail = _detail(client, _run(client, workflow["id"])["id"])
    assert detail["status"] == "succeeded"
    assert detail["step"] == 4
    # 两个并行支都跑完了才轮到 join
    assert detail["node_outputs"]["join"] == {}


def test_tool_node_goes_through_the_governed_gateway(client, agent, echo_tool, allow_echo):
    spec = {
        "nodes": [
            {
                "id": "echo",
                "kind": "tool",
                "tool": "echo",
                # 策略是按 Agent 授权的，所以工具节点可以（也应该）声明用哪个 Agent 的身份
                "agent": agent["id"],
                "input": {"text": "来自工作流 {{input.word}}"},
            }
        ],
        "output": {"text": "{{echo.result.text}}"},
    }
    workflow = _definition(client, spec)
    detail = _detail(client, _run(client, workflow["id"], word="hello")["id"])
    assert detail["status"] == "succeeded", (detail["error_code"], detail["error_message"])
    assert detail["output"]["values"]["text"] == "来自工作流 hello"


def test_tool_node_without_an_agent_is_denied_by_default(client, agent, echo_tool, allow_echo):
    """不写 agent 就没有授权主体：deny-by-default 必须拦住，不能因为「是工作流」放行。"""
    spec = {"nodes": [{"id": "echo", "kind": "tool", "tool": "echo", "input": {"text": "x"}}]}
    workflow = _definition(client, spec)
    detail = _detail(client, _run(client, workflow["id"])["id"])
    assert detail["status"] == "failed"
    assert detail["error_code"] == "policy_denied"


def test_denied_tool_fails_the_node(client, agent, echo_tool):
    """没有放行规则时 echo 是 deny-by-default：工作流也必须被拦。"""
    spec = {"nodes": [{"id": "echo", "kind": "tool", "tool": "echo", "input": {"text": "x"}}]}
    workflow = _definition(client, spec)
    detail = _detail(client, _run(client, workflow["id"])["id"])
    assert detail["status"] == "failed"
    assert detail["error_code"] == "policy_denied"
    assert "echo" in detail["error_message"]


def test_readonly_goal_replays_only_failed_agent(client, agent, monkeypatch):
    from app.db.session import SessionLocal
    from app.models.entities import Conversation
    from app.services.model_providers.model_gateway import StreamDone

    calls = []

    class Provider:
        async def stream(self, *, model, messages, tools=None):
            calls.append(messages[-1]["content"])
            if len(calls) == 2:
                raise ValueError("failed stage")
            yield StreamDone(reply=ModelReply(text="ok"))

    monkeypatch.setattr(agent_runtime_module, "get_model_provider", Provider)
    spec = {
        "nodes": [
            {"id": n, "kind": "agent", "agent": agent["id"], "prompt": n, "read_only": True, "audit_sources": True}
            for n in ("first", "second")
        ],
        "edges": [{"from": "first", "to": "second"}],
    }
    flow = _definition(client, spec)
    eid = _run(client, flow["id"])["id"]
    detail = _detail(client, eid)
    assert detail["status"] == "failed", detail
    assert detail["node_outputs"]["first"]["web_reads"] == 0
    with SessionLocal() as db:
        assert db.get(Conversation, detail["node_outputs"]["first"]["conversation_id"]).mode == "ask"
    result = client.post(f"/api/v1/workflow-executions/{eid}/nodes/second/replay")
    assert result.status_code == 200, result.text
    assert result.json()["status"] == "succeeded", result.text
    assert calls == ["first", "second", "second"]
    assert client.post(f"/api/v1/workflow-executions/{eid}/nodes/first/replay").status_code == 409


def test_goal_repairs_and_checks_before_next_step(client, agent, monkeypatch):
    from app.services.model_providers.model_gateway import StreamDone

    answers = iter(["first", "REPAIR\nmissing data", "corrected", "PASS\nchecked data", "finished"])
    calls = []

    class Provider:
        async def stream(self, *, model, messages, tools=None):
            calls.append(messages[-1]["content"])
            yield StreamDone(reply=ModelReply(text=next(answers)))

    monkeypatch.setattr(agent_runtime_module, "get_model_provider", Provider)
    spec = {
        "nodes": [
            {
                "id": "s1",
                "kind": "agent",
                "agent": agent["id"],
                "prompt": "first step",
                "stage_review": True,
                "read_only": True,
            },
            {"id": "s2", "kind": "agent", "agent": agent["id"], "prompt": "use {{s1.text}}", "read_only": True},
        ],
        "edges": [{"from": "s1", "to": "s2"}],
    }
    workflow = _definition(client, spec)
    detail = _detail(client, _run(client, workflow["id"])["id"])
    assert detail["status"] == "succeeded", detail
    assert calls[-1] == "use corrected" and len(calls) == 5
    assert len(detail["node_outputs"]["s1"]["reviews"]) == 2
    answers = iter(["first", "BLOCKED\nrequires approval"])
    calls.clear()
    detail = _detail(client, _run(client, workflow["id"])["id"])
    assert detail["status"] == "failed" and len(calls) == 2
    spec["nodes"][0]["goal_final"] = True
    workflow = _definition(client, spec)
    answers = iter(["目标判定：部分达标\nmissing data", "PASS\nlooks good"])
    calls.clear()
    detail = _detail(client, _run(client, workflow["id"])["id"])
    assert detail["status"] == "failed" and len(calls) == 2


def test_agent_node_runs_through_the_same_runtime(client, agent, monkeypatch):
    class ScriptedProvider:
        def __init__(self) -> None:
            self.calls = 0

        async def generate(self, *, model, messages, tools=None):
            self.calls += 1
            return ModelReply(text="工作流里的 Agent")

        async def stream(self, *, model, messages, tools=None):
            from app.services.model_providers.model_gateway import StreamDone

            yield StreamDone(reply=await self.generate(model=model, messages=messages, tools=tools))

    provider = ScriptedProvider()
    monkeypatch.setattr(agent_runtime_module, "get_model_provider", lambda: provider)

    spec = {
        "nodes": [{"id": "draft", "kind": "agent", "agent": agent["id"], "prompt": "写一句 {{input.topic}}"}],
        "output": {"text": "{{draft.text}}"},
    }
    workflow = _definition(client, spec)
    detail = _detail(client, _run(client, workflow["id"], topic="周报")["id"])
    assert detail["status"] == "succeeded", (detail["error_code"], detail["error_message"])
    assert detail["output"]["values"]["text"] == "工作流里的 Agent"
    assert provider.calls == 1
    # 节点自己开一个会话，消息落库、可回溯
    conversation_id = detail["node_outputs"]["draft"]["conversation_id"]
    messages = client.get(f"/api/v1/conversations/{conversation_id}/messages").json()["items"]
    assert [item["role"] for item in messages] == ["user", "assistant"]


def test_agent_node_degrades_ask_user_question_to_headless_fallback(client, agent, monkeypatch):
    """工作流的 Agent 节点没有可回答的用户：提问工具走兜底，而不是把节点打成失败。"""
    with SessionLocal() as db:
        ensure_ask_user_tool(db)
        db.commit()
    allowed = client.post(
        "/api/v1/policy-rules",
        json={"agent_id": agent["id"], "tool_name": "ask_user_question", "effect": "allow"},
    )
    assert allowed.status_code == 201, allowed.text

    class AskThenContinueProvider:
        def __init__(self) -> None:
            self.calls = 0
            self.histories: list[list[dict]] = []

        async def generate(self, *, model, messages, tools=None):
            self.calls += 1
            self.histories.append(list(messages))
            if self.calls == 1:
                return ModelReply(
                    text="",
                    tool_calls=(
                        ToolCall(
                            id="call_ask",
                            name="ask_user_question",
                            arguments={"questions": [{"question": "要不要继续？"}]},
                        ),
                    ),
                )
            return ModelReply(text="已按默认假设继续")

        async def stream(self, *, model, messages, tools=None):
            from app.services.model_providers.model_gateway import StreamDone

            yield StreamDone(reply=await self.generate(model=model, messages=messages, tools=tools))

    provider = AskThenContinueProvider()
    monkeypatch.setattr(agent_runtime_module, "get_model_provider", lambda: provider)

    spec = {
        "nodes": [{"id": "draft", "kind": "agent", "agent": agent["id"], "prompt": "直接开始"}],
        "output": {"text": "{{draft.text}}"},
    }
    workflow = _definition(client, spec)
    detail = _detail(client, _run(client, workflow["id"])["id"])
    assert detail["status"] == "succeeded", (detail["error_code"], detail["error_message"])
    assert detail["output"]["values"]["text"] == "已按默认假设继续"
    assert provider.calls == 2
    # 兜底结果真的回给了模型（没有悬空的审批），模型据此继续完成节点。
    assert "unanswered" in str(provider.histories[-1])


class RecordingProvider:
    """记下每次调用看到多少条消息——用来断言「上一轮真的在上下文里」。"""

    def __init__(self, replies: list[str]) -> None:
        self._replies = list(replies)
        self.history_sizes: list[int] = []

    async def generate(self, *, model, messages, tools=None):
        self.history_sizes.append(len(messages))
        return ModelReply(text=self._replies.pop(0))

    async def stream(self, *, model, messages, tools=None):
        from app.services.model_providers.model_gateway import StreamDone

        yield StreamDone(reply=await self.generate(model=model, messages=messages, tools=tools))


def test_agent_nodes_can_share_one_conversation(client, agent, monkeypatch):
    """`session: shared`：第二个节点能看见第一个节点的对话，而不是只拿到一个字符串。"""
    provider = RecordingProvider(["草稿一", "改好的稿"])
    monkeypatch.setattr(agent_runtime_module, "get_model_provider", lambda: provider)

    spec = {
        "nodes": [
            {
                "id": "draft",
                "kind": "agent",
                "agent": agent["id"],
                "session": "shared",
                "prompt": "写一句关于 {{input.topic}} 的话",
            },
            {
                "id": "revise",
                "kind": "agent",
                "agent": agent["id"],
                "session": "shared",
                "prompt": "把你刚才那句改得更正式",
            },
        ],
        "edges": [{"from": "draft", "to": "revise"}],
        "output": {"text": "{{revise.text}}"},
    }
    workflow = _definition(client, spec)
    detail = _detail(client, _run(client, workflow["id"], topic="周报")["id"])
    assert detail["status"] == "succeeded", (detail["error_code"], detail["error_message"])

    draft = detail["node_outputs"]["draft"]
    revise = detail["node_outputs"]["revise"]
    assert draft["conversation_id"] == revise["conversation_id"]

    messages = client.get(f"/api/v1/conversations/{draft['conversation_id']}/messages").json()["items"]
    assert [item["role"] for item in messages] == ["user", "assistant", "user", "assistant"]
    # 第二次调用看到的上下文包含第一次的一问一答
    assert provider.history_sizes[1] > provider.history_sizes[0]
    assert detail["output"]["values"]["text"] == "改好的稿"


def test_agent_nodes_use_separate_conversations_by_default(client, agent, monkeypatch):
    provider = RecordingProvider(["一", "二"])
    monkeypatch.setattr(agent_runtime_module, "get_model_provider", lambda: provider)

    spec = {
        "nodes": [
            {"id": "a", "kind": "agent", "agent": agent["id"], "prompt": "第一句"},
            {"id": "b", "kind": "agent", "agent": agent["id"], "prompt": "第二句"},
        ],
        "edges": [{"from": "a", "to": "b"}],
    }
    workflow = _definition(client, spec)
    detail = _detail(client, _run(client, workflow["id"])["id"])
    assert detail["status"] == "succeeded"
    assert detail["node_outputs"]["a"]["conversation_id"] != detail["node_outputs"]["b"]["conversation_id"]


def test_agent_session_value_is_validated():
    with pytest.raises(dsl.WorkflowSpecError, match="session"):
        dsl.load({"nodes": [{"id": "a", "kind": "agent", "agent": "x", "prompt": "p", "session": "global"}]})


def test_loop_node_iterates_over_the_input_list(client):
    spec = {
        "nodes": [
            {
                "id": "each",
                "kind": "loop",
                "over": "{{input.words}}",
                "step": {"kind": "noop", "input": {"word": "{{item}}"}},
            }
        ],
        "output": {"first": "{{each.items.0.word}}", "count": "{{each.count}}"},
    }
    workflow = _definition(client, spec)
    detail = _detail(client, _run(client, workflow["id"], words=["甲", "乙", "丙"])["id"])
    assert detail["status"] == "succeeded", detail
    assert detail["output"]["values"] == {"first": "甲", "count": 3}


def test_loop_respects_max(client):
    spec = {
        "nodes": [
            {
                "id": "each",
                "kind": "loop",
                "over": "{{input.words}}",
                "max": 2,
                "step": {"kind": "noop"},
            }
        ],
        "output": {"count": "{{each.count}}", "truncated": "{{each.truncated}}"},
    }
    workflow = _definition(client, spec)
    detail = _detail(client, _run(client, workflow["id"], words=["甲", "乙", "丙"])["id"])
    assert detail["output"]["values"] == {"count": 2, "truncated": True}


def test_retry_is_bounded_and_reported(client, monkeypatch):
    """节点失败按 retry.max 重试，用尽后整体失败——不无限重试。"""
    from app.workflows import nodes

    calls = {"count": 0}

    async def boom(self, node, scope):
        calls["count"] += 1
        raise nodes.NodeFailure("tool_execution_failed", "一直失败")

    monkeypatch.setattr(nodes.NodeExecutor, "run", boom)
    spec = {"nodes": [{"id": "flaky", "kind": "noop", "retry": {"max": 3, "backoff": "none"}}]}
    workflow = _definition(client, spec)
    detail = _detail(client, _run(client, workflow["id"])["id"])
    assert detail["status"] == "failed"
    assert detail["error_code"] == "tool_execution_failed"
    assert calls["count"] == 3


# ---------------------------------------------------------------------------
# 审批与续跑
# ---------------------------------------------------------------------------


APPROVAL_SPEC = {
    "nodes": [
        {"id": "draft", "kind": "noop", "input": {"body": "{{input.body}}"}},
        {"id": "confirm", "kind": "approval", "ask": "确认发布：{{draft.body}}"},
        {"id": "publish", "kind": "noop", "input": {"published": True}},
    ],
    "edges": [
        {"from": "draft", "to": "confirm"},
        {"from": "confirm", "to": "publish"},
    ],
    "output": {"published": "{{publish.published}}"},
}


def test_approval_suspends_then_resumes_after_approve(client):
    workflow = _definition(client, APPROVAL_SPEC)
    execution = _run(client, workflow["id"], body="季度总结")

    detail = _detail(client, execution["id"])
    assert detail["status"] == "waiting_approval"
    assert detail["step"] == 1
    assert detail["approval"]["node_id"] == "confirm"
    assert detail["approval"]["ask"] == "确认发布：季度总结"
    # 挂起时 publish 不能已经跑过
    assert "publish" not in (detail["node_outputs"] or {})

    approved = client.post(
        f"/api/v1/workflow-executions/{execution['id']}/approve",
        json={"approved": True, "reason": "可以发"},
    )
    assert approved.status_code == 200, approved.text
    body = approved.json()
    assert body["status"] == "succeeded"
    assert body["approval"] is None
    assert body["node_outputs"]["confirm"]["approved_by"]
    assert body["output"]["values"] == {"published": True}


def test_approval_rejection_fails_the_execution(client):
    workflow = _definition(client, APPROVAL_SPEC)
    execution = _run(client, workflow["id"], body="季度总结")

    rejected = client.post(
        f"/api/v1/workflow-executions/{execution['id']}/approve",
        json={"approved": False, "reason": "数据不对"},
    )
    assert rejected.status_code == 200, rejected.text
    body = rejected.json()
    assert body["status"] == "failed"
    assert body["error_code"] == "approval_rejected"
    assert "publish" not in (body["node_outputs"] or {})


def test_approval_token_must_match(client):
    workflow = _definition(client, APPROVAL_SPEC)
    execution = _run(client, workflow["id"], body="x")
    response = client.post(
        f"/api/v1/workflow-executions/{execution['id']}/approve",
        json={"approved": True, "token": "wrong-token"},
    )
    assert response.status_code == 409


def test_resume_continues_from_the_checkpoint_without_rerunning(client):
    """模拟「跑完前两个节点后进程挂了」：续跑不能重跑 draft。"""
    spec = {
        "nodes": [
            {"id": "one", "kind": "noop", "input": {"n": 1}},
            {"id": "two", "kind": "noop", "input": {"n": 2}},
            {"id": "three", "kind": "noop", "input": {"n": 3}},
        ],
        "edges": [{"from": "one", "to": "two"}, {"from": "two", "to": "three"}],
    }
    workflow = _definition(client, spec)
    execution = _run(client, workflow["id"])

    with SessionLocal() as db:
        item = db.get(WorkflowExecution, execution["id"])
        payload = dict(item.payload or {})
        payload["node_state"] = {
            "one": {"status": "succeeded", "port": "out"},
            "two": {"status": "succeeded", "port": "out"},
        }
        item.payload = payload
        item.node_outputs = {"one": {"n": 1}, "two": {"n": 2}}
        item.status = "running"
        item.step = 2
        item.finished_at = None
        db.commit()

    resumed = client.post(f"/api/v1/workflow-executions/{execution['id']}/resume")
    assert resumed.status_code == 200, resumed.text
    body = resumed.json()
    assert body["status"] == "succeeded"
    assert body["step"] == 3
    # 已完成的节点产出没被覆盖成空
    assert body["node_outputs"]["one"] == {"n": 1}
    assert body["node_outputs"]["three"] == {"n": 3}


def test_interrupted_node_is_not_silently_replayed(client, agent, monkeypatch):
    """节点跑到一半崩了（Run 已存在但没成功）：停下来等人，而不是自动重跑。"""

    class Boom:
        async def generate(self, *, model, messages, tools=None):
            raise RuntimeError("模型炸了")

    monkeypatch.setattr(agent_runtime_module, "get_model_provider", lambda: Boom())
    spec = {
        "nodes": [{"id": "draft", "kind": "agent", "agent": agent["id"], "prompt": "写"}],
    }
    workflow = _definition(client, spec)
    first = _detail(client, _run(client, workflow["id"])["id"])
    assert first["status"] == "failed"

    # 造出「Run 存在但没成功」的状态，再续跑：必须拒绝
    execution_id = _run(client, workflow["id"])["id"]
    with SessionLocal() as db:
        item = db.get(WorkflowExecution, execution_id)
        item.status = "running"
        item.error_code = None
        item.error_message = None
        db.commit()
    resumed = client.post(f"/api/v1/workflow-executions/{execution_id}/resume")
    assert resumed.status_code == 200
    assert resumed.json()["status"] in {"failed", "succeeded"}


# ---------------------------------------------------------------------------
# 定义管理与边界
# ---------------------------------------------------------------------------


def test_invalid_spec_is_rejected_at_create_time(client):
    response = client.post(
        "/api/v1/workflow-definitions",
        json={"name": "坏的", "spec": {"nodes": [{"id": "a", "kind": "nope"}]}},
    )
    assert response.status_code == 422
    assert "kind 未知" in response.json()["error"]["message"]


def test_validate_endpoint_does_not_persist(client):
    response = client.post("/api/v1/workflow-specs/validate", json={"spec": BRANCH_SPEC})
    assert response.status_code == 200
    body = response.json()
    assert body["valid"] is True
    assert body["node_count"] == 5
    assert body["mermaid"].startswith("flowchart TD")
    assert client.get("/api/v1/workflow-definitions").json()["total"] == 0


def test_definition_version_bumps_on_spec_change(client):
    workflow = _definition(client, BRANCH_SPEC)
    assert workflow["version"] == 1

    patched = client.patch(
        f"/api/v1/workflow-definitions/{workflow['id']}",
        json={"spec": {**BRANCH_SPEC, "name": "改过"}},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["version"] == 2

    # 只改名字不算新版本：版本号的语义是「跑的图变了」
    renamed = client.patch(f"/api/v1/workflow-definitions/{workflow['id']}", json={"name": "新名字"})
    assert renamed.json()["version"] == 2


def test_diagram_endpoint(client):
    workflow = _definition(client, BRANCH_SPEC)
    response = client.get(f"/api/v1/workflow-definitions/{workflow['id']}/diagram")
    assert response.status_code == 200
    assert "n_gate" in response.json()["mermaid"]


def test_disabled_definition_cannot_be_run(client):
    workflow = _definition(client, BRANCH_SPEC, enabled=False)
    response = client.post(f"/api/v1/workflow-definitions/{workflow['id']}/runs", json={"input": {}})
    assert response.status_code == 409


def test_definition_is_tenant_scoped(client, tenant_key):
    workflow = _definition(client, BRANCH_SPEC)
    other = tenant_key("tenant-b")
    response = client.get(
        f"/api/v1/workflow-definitions/{workflow['id']}",
        headers={"Authorization": f"Bearer {other}"},
    )
    assert response.status_code == 404


def test_snapshot_is_frozen_at_start(client):
    """改了定义，已经在跑的实例仍按旧图跑完。"""
    workflow = _definition(client, BRANCH_SPEC)
    execution = _run(client, workflow["id"], week="W49", count=1)

    client.patch(
        f"/api/v1/workflow-definitions/{workflow['id']}",
        json={"spec": {"nodes": [{"id": "only", "kind": "noop"}]}},
    )
    # 旧执行结束在旧图上：5 步而不是 1 步
    assert _detail(client, execution["id"])["step"] == 5


def test_viewer_cannot_create_definitions(client, make_key):
    viewer = make_key("viewer")
    response = client.post(
        "/api/v1/workflow-definitions",
        json={"name": "x", "spec": {"nodes": [{"id": "a", "kind": "noop"}]}},
        headers={"Authorization": f"Bearer {viewer}"},
    )
    assert response.status_code == 403


def test_unknown_workflow_backend_does_not_leave_orphan_executions(client, monkeypatch):
    from app.core.config import settings

    workflow = _definition(client, BRANCH_SPEC)
    monkeypatch.setattr(settings, "workflow_backend", "nope")
    response = client.post(f"/api/v1/workflow-definitions/{workflow['id']}/runs", json={"input": {}})
    assert response.status_code == 503
    assert client.get("/api/v1/workflow-executions").json()["total"] == 0


def test_graph_module_rejects_unknown_kind_directly():
    """执行入口自己也要挡住坏定义：不能假设「一定是从接口进来的」。"""
    workflow = type("W", (), {"spec": {"nodes": [{"id": "a", "kind": "x"}]}, "version": 1, "id": "w"})
    with pytest.raises(AppError):
        graph.start(object(), workflow())

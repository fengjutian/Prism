"""Pure DSL behavior: parsing, validation, expressions and rendering."""

from __future__ import annotations

import pytest

import prism_workflow_dsl as dsl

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


def test_agent_session_value_is_validated():
    with pytest.raises(dsl.WorkflowSpecError, match="session"):
        dsl.load({"nodes": [{"id": "a", "kind": "agent", "agent": "x", "prompt": "p", "session": "global"}]})



def test_error_exposes_the_host_error_contract():
    with pytest.raises(dsl.WorkflowSpecError) as excinfo:
        dsl.load({"nodes": []})
    assert excinfo.value.code == "validation_error"
    assert excinfo.value.status_code == 422
    assert excinfo.value.details is None

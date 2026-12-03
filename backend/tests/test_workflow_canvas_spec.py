"""前后端一致性：画布产出的 spec 必须能被后端原样接受。

**为什么要有这条。** 画布（前端）与执行器（后端）对「同一份定义」的理解
可能悄悄分叉：画布存的是糖形态（`next` / `then` / `else`）+ `position`，
后端 `dsl.load()` 展开成边表再执行。如果两边对「糖怎么展开」「端口怎么算」
的理解不一致，症状是**保存成功、运行结果不对**——最难查的那一类。

这里的 spec 是前端 `frontend/src/features/workflows/workflowGraph.ts` 的
`graphToSpec()` 的**真实产物**（由该模块的用例生成，见同目录 `.tmp-dump`），
不是手写的——手写一份就等于让两边各自证明自己。

同时锁住「糖展开后语义不变」：分支的 then / else 必须落到两个不同的端口，
且分支节点的出边不能是裸的 `next`（后端 422 的典型原因）。
"""

from __future__ import annotations

import json
from pathlib import Path

from app.workflows import dsl

# 前端画布转换层的真实产物。改动前端 workflowGraph.ts 后要重新生成。
CANVAS_SPEC = {
    "name": "画布往返一致性",
    "nodes": [
        {
            "id": "draft",
            "kind": "agent",
            "agent": "writer",
            "prompt": "写 {{input.topic}}",
            "position": {"x": 10, "y": 20},
            "next": "gate",
        },
        {
            "id": "gate",
            "kind": "branch",
            "when": "{{draft.text}} != ''",
            "position": {"x": 0, "y": 0},
            "then": "yes",
            "else": "no",
        },
        {
            "id": "yes",
            "kind": "noop",
            "position": {"x": 0, "y": 0},
            "next": "done",
        },
        {
            "id": "no",
            "kind": "noop",
            "position": {"x": 0, "y": 0},
            "next": "done",
        },
        {
            "id": "done",
            "kind": "approval",
            "ask": "发布？",
            "position": {"x": 0, "y": 0},
        },
    ],
    "output": {"body": "{{draft.text}}"},
}


def test_canvas_spec_is_accepted_by_the_backend():
    """画布存的那份 spec，后端必须能原样校验通过。"""
    spec = dsl.load(CANVAS_SPEC)
    assert len(spec.nodes) == 5
    # draft→gate、gate→yes、gate→no、yes→done、no→done
    assert len(spec.edges) == 5


def test_canvas_sugar_expands_to_the_expected_ports():
    """糖展开后：分支两条边分别落到 true / false 端口，其余是默认端口。"""
    stored = dsl.load(CANVAS_SPEC).to_dict()
    ports = {(edge["from"], edge["to"]): edge.get("port") for edge in stored["edges"]}
    assert ports[("gate", "yes")] == "true"
    assert ports[("gate", "no")] == "false"
    assert ports[("draft", "gate")] is None
    assert ports[("yes", "done")] is None
    assert ports[("no", "done")] is None


def test_canvas_spec_normalizes_without_losing_semantics():
    """归一化（存进库的那一步）不能改语义：节点、边、输出都要对得上。"""
    stored = dsl.load(CANVAS_SPEC).to_dict()
    assert {node["id"] for node in stored["nodes"]} == {"draft", "gate", "yes", "no", "done"}
    assert stored["output"] == {"body": "{{draft.text}}"}
    # 糖字段不入库，展开成边表
    assert all("then" not in node for node in stored["nodes"])
    assert all("next" not in node for node in stored["nodes"])


def test_canvas_spec_keeps_positions_through_normalization():
    """坐标是编辑器状态：归一化后必须还在，否则刷新画布布局全丢。"""
    stored = dsl.load(CANVAS_SPEC).to_dict()
    positions = {node["id"]: node.get("position") for node in stored["nodes"]}
    assert positions["draft"] == {"x": 10, "y": 20}
    assert positions["gate"] == {"x": 0, "y": 0}


def test_canvas_spec_is_rejected_when_a_branch_loses_its_ports():
    """画布把分支的出边删光时，后端必须拒——不能存下一份跑不对的定义。"""
    broken = {
        "name": "断掉的分支出边",
        "nodes": [
            {"id": "gate", "kind": "branch", "when": "1 > 0"},
            {"id": "yes", "kind": "noop"},
        ],
        "edges": [],
    }
    try:
        dsl.load(broken)
    except Exception as exc:  # noqa: BLE001 - 只关心「拒了」，不绑死异常类型
        assert "出边" in str(exc)
    else:  # pragma: no cover - 走到这里说明后端没拦住
        raise AssertionError("没有出边的分支被放过了")

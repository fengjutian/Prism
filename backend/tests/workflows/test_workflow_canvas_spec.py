"""前后端一致性：画布产出的 spec 必须能被后端原样接受。

**为什么要有这条。** 画布（前端）与执行器（后端）对「同一份定义」的理解
可能悄悄分叉：画布存的是糖形态（`next` / `then` / `else`）+ `position`，
后端 `dsl.load()` 展开成边表再执行。如果两边对「糖怎么展开」「端口怎么算」
的理解不一致，症状是**保存成功、运行结果不对**——最难查的那一类。

## spec 从哪来

**不是手写的，是前端生成的。** 文件
`frontend/tests/fixtures/canvas-spec.fixture.json` 由前端 `workflowGraph.ts` 的用例
（`frontend/src/features/workflows/canvasSpecFixture.test.ts`）生成：

```bash
cd frontend && npx vitest run src/features/workflows/canvasSpecFixture.test.ts
```

手抄一份就等于让前后端各自证明自己：改了前端而忘了改后端，
那条测试照样绿。所以这里读文件，不读常量。

如果文件不存在（没跑生成步骤），测试**失败**而不是跳过——
「没有证据」不能当成「没问题」。
"""

from __future__ import annotations

import json
from pathlib import Path

import prism_workflow_dsl as dsl
import pytest

REPO = Path(__file__).resolve().parents[3]
CANVAS_SPEC_PATH = REPO / "frontend" / "tests" / "fixtures" / "canvas-spec.fixture.json"


@pytest.fixture(scope="module")
def canvas_spec() -> dict:
    if not CANVAS_SPEC_PATH.is_file():
        pytest.fail(
            f"找不到前端生成的画布 spec：{CANVAS_SPEC_PATH}；"
            "先跑 `cd frontend && npx vitest run src/features/workflows/canvasSpecFixture.test.ts`"
        )
    return json.loads(CANVAS_SPEC_PATH.read_text(encoding="utf-8"))


def test_canvas_spec_is_accepted_by_the_backend(canvas_spec: dict):
    """画布存的那份 spec，后端必须能原样校验通过。"""
    spec = dsl.load(canvas_spec)
    assert len(spec.nodes) == 5
    # draft→gate、gate→yes、gate→no、yes→done、no→done
    assert len(spec.edges) == 5


def test_canvas_sugar_expands_to_the_expected_ports(canvas_spec: dict):
    """糖展开后：分支两条边分别落到 true / false 端口，其余是默认端口。"""
    stored = dsl.load(canvas_spec).to_dict()
    ports = {(edge["from"], edge["to"]): edge.get("port") for edge in stored["edges"]}
    assert ports[("gate", "yes")] == "true"
    assert ports[("gate", "no")] == "false"
    assert ports[("draft", "gate")] is None
    assert ports[("yes", "done")] is None
    assert ports[("no", "done")] is None


def test_canvas_spec_normalizes_without_losing_semantics(canvas_spec: dict):
    """归一化（存进库的那一步）不能改语义：节点、边、输出都要对得上。"""
    stored = dsl.load(canvas_spec).to_dict()
    assert {node["id"] for node in stored["nodes"]} == {"draft", "gate", "yes", "no", "done"}
    assert stored["output"] == {"body": "{{draft.text}}"}
    # 糖字段不入库，展开成边表
    assert all("then" not in node for node in stored["nodes"])
    assert all("next" not in node for node in stored["nodes"])


def test_canvas_spec_keeps_positions_through_normalization(canvas_spec: dict):
    """坐标是编辑器状态：归一化后必须还在，否则刷新画布布局全丢。"""
    stored = dsl.load(canvas_spec).to_dict()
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
    except Exception as exc:
        assert "出边" in str(exc)
    else:  # pragma: no cover - 走到这里说明后端没拦住
        raise AssertionError("没有出边的分支被放过了")

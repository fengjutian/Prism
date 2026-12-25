"""工作流表达式：白名单函数、字段/下标、三元与安全边界。"""

from __future__ import annotations

import pytest

import prism_workflow_dsl as dsl


def test_functions_and_methods():
    scope = {
        "items": [1, 2, 3, 4],
        "result": {"answer": "申请退款已受理", "score": 82},
        "name": "  Alice  ",
        "tags": ["a", "b"],
    }
    assert dsl.evaluate("len(items) > 3", scope) is True
    assert dsl.evaluate("result.answer.contains('退款')", scope) is True
    assert dsl.evaluate("result.answer.startsWith('申请')", scope) is True
    assert dsl.evaluate("result.score >= 80 and 'a' in tags", scope) is True
    assert dsl.evaluate_value("upper(trim(name))", scope) == "ALICE"
    assert dsl.evaluate_value("join(tags, '-')", scope) == "a-b"
    assert dsl.evaluate_value("slice(name, 2, 4)", scope) == "Al"
    assert dsl.evaluate_value("'high' if result.score > 80 else 'low'", scope) == "high"


def test_indexing_and_attribute_access():
    scope = {"items": [{"id": "a"}, {"id": "b"}], "obj": {"k": "v"}}
    assert dsl.evaluate("items[0].id == 'a'", scope) is True
    assert dsl.evaluate("obj['k'] == 'v'", scope) is True
    assert dsl.resolve("{{items[1].id}}", scope) == "b"
    assert dsl.resolve("{{obj['k']}}", scope) == "v"


def test_templates_can_use_expressions():
    scope = {"items": [1, 2, 3], "name": "alice"}
    assert dsl.resolve("共 {{len(items)}} 项", scope) == "共 3 项"
    assert dsl.resolve("{{upper(name)}}", scope) == "ALICE"
    # 整串是表达式时保留原始类型
    assert dsl.resolve("{{len(items)}}", scope) == 3


def test_old_syntax_still_works():
    scope = {"input": {"count": 3, "items": [1, 2]}}
    assert dsl.evaluate("{{input.count}} > 0", scope) is True
    assert dsl.evaluate("{{input.count}} == 0", scope) is False
    assert dsl.resolve("共 {{input.count}} 条", scope) == "共 3 条"


@pytest.mark.parametrize(
    "expression",
    [
        "__import__('os').system('echo hi')",
        "open('/etc/passwd')",
        "[x for x in items]",
        "(lambda: 1)()",
        "items.__class__",
        "eval('1+1')",
    ],
)
def test_dangerous_or_unsupported_forms_are_rejected(expression):
    with pytest.raises(dsl.WorkflowSpecError, match="不支持"):
        dsl.evaluate(expression, {"items": [1, 2, 3]})


def test_missing_variable_is_reported():
    with pytest.raises(dsl.WorkflowSpecError, match="变量不存在|不存在"):
        dsl.evaluate("missing > 1", {})

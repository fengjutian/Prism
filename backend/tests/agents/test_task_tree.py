"""任务树规范化的测试：重点是畸形输入不抛异常、截断与依赖修剪都可观察。"""

from typing import cast

import pytest

from app.services.agents.planning.task_tree import describe, flatten, parse_tree, ready_nodes, rollup


def _children(node: dict[str, object]) -> list[dict[str, object]]:
    raw = node.get("children")
    if not isinstance(raw, list):
        return []
    return [cast("dict[str, object]", item) for item in cast("list[object]", raw) if isinstance(item, dict)]


def test_parse_tree_normalizes_missing_and_wrong_fields():
    tree = parse_tree(
        {
            "title": "根任务",
            "status": "unknown",
            "children": [
                {"title": "子任务一", "status": "done", "depends_on": "nope"},
                {"id": "n2", "title": "子任务二", "criteria": ["第一条", 42, "第二条"]},
            ],
        }
    )
    assert tree["id"] == "n1"
    assert tree["status"] == "pending"
    children = _children(tree)
    assert [child["title"] for child in children] == ["子任务一", "子任务二"]
    assert children[0]["id"] == "n2"
    assert children[1]["id"] == "n2-2"
    assert children[0]["status"] == "done"
    assert children[1]["criteria"] == ["第一条", "第二条"]


def test_parse_tree_truncates_depth_and_keeps_the_boundary_level():
    tree = parse_tree(
        {
            "title": "根",
            "children": [
                {"title": "一层", "children": [{"title": "二层", "children": [{"title": "三层"}]}]},
            ],
        },
        max_depth=2,
    )
    assert tree["truncated_depth"] is True
    second = _children(_children(tree)[0])[0]
    assert second["title"] == "二层"
    assert _children(second) == []
    assert "三层" not in describe(tree)


def test_parse_tree_truncates_nodes_in_preorder():
    tree = parse_tree({"title": "根", "children": [{"title": f"子{i}"} for i in range(5)]}, max_nodes=3)
    assert tree["truncated_nodes"] is True
    assert [child["title"] for child in _children(tree)] == ["子0", "子1"]


def test_parse_tree_reports_dependency_cycle_but_keeps_the_tree():
    tree = parse_tree(
        {
            "title": "根",
            "children": [
                {"id": "a", "title": "A", "depends_on": ["b"]},
                {"id": "b", "title": "B", "depends_on": ["a"]},
            ],
        }
    )
    assert tree["error"] == "dependency_cycle"
    assert len(_children(tree)) == 2


def test_parse_tree_drops_unknown_and_self_dependencies():
    tree = parse_tree(
        {
            "title": "根",
            "children": [
                {"id": "a", "title": "A", "depends_on": ["ghost", "a"]},
                {"id": "b", "title": "B"},
            ],
        }
    )
    assert tree["error"] == ""
    assert _children(tree)[0]["depends_on"] == []


def test_parse_tree_renames_duplicate_ids():
    tree = parse_tree({"title": "根", "children": [{"id": "x", "title": "A"}, {"id": "x", "title": "B"}]})
    assert [child["id"] for child in _children(tree)] == ["x", "x-2"]


@pytest.mark.parametrize("payload", [None, "", "not json", "[1, 2]", 42, b"bytes"])
def test_parse_tree_returns_invalid_shape_for_junk(payload):
    tree = parse_tree(payload)
    assert tree["error"] == "invalid_shape"
    assert tree["children"] == []
    assert tree["status"] == "pending"
    assert tree["truncated_depth"] is False
    assert tree["truncated_nodes"] is False


def test_parse_tree_never_raises_on_malformed_nodes():
    tree = parse_tree({"title": 5, "children": ["nope", 7, {"id": "a", "depends_on": {"x": 1}}]})
    assert tree["error"] == ""
    assert tree["title"] == "n1"
    assert len(_children(tree)) == 1


def test_flatten_returns_preorder_with_depth_and_parent():
    tree = parse_tree(
        {
            "title": "根",
            "children": [
                {"id": "a", "title": "A"},
                {"id": "b", "title": "B", "children": [{"id": "c", "title": "C"}]},
            ],
        }
    )
    flat = flatten(tree)
    assert [item["id"] for item in flat] == ["n1", "a", "b", "c"]
    assert [item["depth"] for item in flat] == [0, 1, 1, 2]
    assert [item["parent_id"] for item in flat] == ["", "n1", "n1", "b"]
    assert [item["title"] for item in flat] == ["根", "A", "B", "C"]


def test_rollup_counts_leaves_only():
    tree = parse_tree(
        {
            "title": "根",
            "children": [
                {
                    "id": "a",
                    "title": "A",
                    "status": "done",
                    "children": [
                        {"id": "a1", "title": "A1", "status": "done"},
                        {"id": "a2", "title": "A2", "status": "done"},
                    ],
                },
                {
                    "id": "b",
                    "title": "B",
                    "children": [
                        {"id": "b1", "title": "B1", "status": "done"},
                        {"id": "b2", "title": "B2", "status": "pending"},
                    ],
                },
            ],
        }
    )
    assert rollup(tree) == {
        "total": 4,
        "done": 3,
        "running": 0,
        "pending": 1,
        "blocked": 0,
        "percent": 75,
    }


def test_rollup_handles_blocked_and_empty_trees():
    tree = parse_tree({"title": "根", "children": [{"id": "a", "title": "A", "status": "blocked"}]})
    counts = rollup(tree)
    assert counts["blocked"] == 1
    assert counts["percent"] == 0
    assert rollup(parse_tree(None)) == {
        "total": 0,
        "done": 0,
        "running": 0,
        "pending": 0,
        "blocked": 0,
        "percent": 0,
    }


def test_ready_nodes_is_stable_and_skips_blocked_dependencies():
    tree = parse_tree(
        {
            "title": "根",
            "children": [
                {"id": "a", "title": "A", "depends_on": ["b"]},
                {"id": "b", "title": "B", "status": "blocked"},
                {"id": "c", "title": "C"},
            ],
        }
    )
    assert ready_nodes(tree) == ["c"]
    assert ready_nodes(tree) == ready_nodes(tree)


def test_ready_nodes_keeps_declaration_order():
    tree = parse_tree({"title": "根", "children": [{"id": "z", "title": "Z"}, {"id": "y", "title": "Y"}]})
    assert ready_nodes(tree) == ["z", "y"]


def test_ready_nodes_inherits_ancestor_dependencies():
    tree = parse_tree(
        {
            "title": "根",
            "children": [
                {
                    "id": "p",
                    "title": "P",
                    "depends_on": ["q"],
                    "children": [{"id": "p1", "title": "P1"}],
                },
                {"id": "q", "title": "Q", "status": "pending"},
            ],
        }
    )
    assert ready_nodes(tree) == ["q"]


def test_describe_lists_nodes_and_summarizes():
    tree = parse_tree(
        {
            "title": "根任务",
            "children": [
                {"id": "a", "title": "子任务 A", "status": "done"},
                {"id": "b", "title": "子任务 B"},
            ],
        }
    )
    text = describe(tree)
    assert "1. [pending] 根任务" in text
    assert "  2. [done] 子任务 A" in text
    assert "  3. [pending] 子任务 B" in text
    assert text.endswith("共 2 项，已完成 1 项")


def test_describe_respects_the_length_limit():
    tree = parse_tree(
        {
            "title": "根",
            "children": [{"id": f"n{i}", "title": f"子任务 {i} " + "很长的标题" * 40} for i in range(40)],
        }
    )
    text = describe(tree)
    assert len(text) <= 2000
    assert text.endswith("项，已完成 0 项")

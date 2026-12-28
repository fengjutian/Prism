"""自主规划规范化的测试：重点是步骤丢弃规则、授权缺口的两类原因、渲染长度上限。"""

from app.services.agents.planning.autonomous_plan import (
    authorization_gaps,
    parse_steps,
    plan_digest,
    render_steps,
)


def test_parse_steps_normalizes_fields_and_indexes_from_one():
    steps = parse_steps(
        {
            "steps": [
                {"tool": "  shell.exec  ", "purpose": "跑测试", "stage": "s1", "status": "done"},
                {"tool": "browser.open", "purpose": "看页面"},
            ]
        }
    )
    assert [step["index"] for step in steps] == [1, 2]
    assert steps[0]["tool"] == "shell.exec"
    assert steps[0]["purpose"] == "跑测试"
    assert steps[0]["stage"] == "s1"
    assert steps[0]["status"] == "done"
    assert steps[1]["status"] == "pending"
    assert steps[1]["needs_authorization"] is False


def test_parse_steps_drops_entries_without_a_usable_tool():
    steps = parse_steps({"steps": [{"purpose": "没有工具"}, {"tool": "   "}, "nope", {"tool": "ok"}]})
    assert [step["tool"] for step in steps] == ["ok"]


def test_parse_steps_truncates_to_max_steps():
    steps = parse_steps({"steps": [{"tool": f"t{i}"} for i in range(30)]}, max_steps=5)
    assert [step["tool"] for step in steps] == ["t0", "t1", "t2", "t3", "t4"]


def test_parse_steps_accepts_lists_and_json_strings():
    assert parse_steps([{"tool": "a"}])[0]["tool"] == "a"
    assert parse_steps('{"steps": [{"tool": "a"}]}')[0]["tool"] == "a"
    assert parse_steps('[{"tool": "a"}]')[0]["tool"] == "a"


def test_parse_steps_returns_empty_list_for_junk():
    assert parse_steps(None) == []
    assert parse_steps("not json") == []
    assert parse_steps({"other": 1}) == []
    assert parse_steps(42) == []


def test_parse_steps_truncates_long_text():
    steps = parse_steps({"steps": [{"tool": "t" * 500, "purpose": "p" * 500, "stage": "s" * 500}]})
    assert len(steps[0]["tool"]) == 120
    assert len(steps[0]["purpose"]) == 200
    assert len(steps[0]["stage"]) == 120


def test_authorization_gaps_covers_flagged_and_unavailable():
    steps = parse_steps(
        {
            "steps": [
                {"tool": "shell.exec", "needs_authorization": True},
                {"tool": "browser.open"},
                {"tool": "local_directory.read"},
            ]
        }
    )
    gaps = authorization_gaps(steps, ["local_directory.read"])
    assert gaps == [
        {"index": 1, "tool": "shell.exec", "reason": "flagged"},
        {"index": 2, "tool": "browser.open", "reason": "unavailable"},
    ]


def test_authorization_gaps_does_not_modify_the_steps():
    steps = parse_steps({"steps": [{"tool": "shell.exec"}]})
    before = [dict(step) for step in steps]
    gaps = authorization_gaps(steps, [])
    assert gaps == [{"index": 1, "tool": "shell.exec", "reason": "unavailable"}]
    assert steps == before


def test_render_steps_lists_tools_and_purposes():
    steps = parse_steps({"steps": [{"tool": "shell.exec", "purpose": "跑测试"}, {"tool": "browser.open"}]})
    text = render_steps(steps)
    assert "1. shell.exec —— 跑测试" in text
    assert "2. browser.open" in text


def test_render_steps_marks_the_current_step_and_warns_about_authorization():
    steps = parse_steps(
        {
            "steps": [
                {"tool": "shell.exec", "purpose": "跑测试"},
                {"tool": "browser.open", "needs_authorization": True},
            ]
        }
    )
    text = render_steps(steps, current="shell.exec")
    assert "1. shell.exec —— 跑测试（当前进行中）" in text
    assert "部分步骤需要额外授权，未获授权前不要执行。" in text


def test_render_steps_respects_the_length_limit():
    steps = parse_steps({"steps": [{"tool": f"tool_{i}", "purpose": "目的" * 100} for i in range(24)]})
    text = render_steps(steps)
    assert len(text) <= 3000
    assert text.startswith("1. tool_0")


def test_plan_digest_counts_steps():
    steps = parse_steps(
        {
            "steps": [
                {"tool": "a", "status": "done"},
                {"tool": "b"},
                {"tool": "c", "status": "skipped", "needs_authorization": True},
            ]
        }
    )
    assert plan_digest(steps) == {"total": 3, "done": 1, "pending": 1, "needs_authorization": 1}

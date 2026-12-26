"""目标计划契约的用例。

这份契约是 223/225/230/231 共用的：阶段怎么解析、依赖怎么判、
上限怎么算、计划怎么落事件流。判错了这四条能力会一起错，
所以这里逐条钉住边界（畸形输入、环、悬空依赖、截断）。
"""

from __future__ import annotations

import pytest

from app.db.session import SessionLocal
from app.models.entities import RunEvent
from app.services.agents import goal_plan


class _Recorder:
    """只记事件的假 recorder。"""

    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []

    def event(self, event_type: str, **payload) -> None:
        self.events.append((event_type, payload))


def _payload(*stages, criteria=None):
    body = {"stages": list(stages)}
    if criteria is not None:
        body["criteria"] = criteria
    return body


def test_parse_stages_normalizes_a_valid_payload():
    stages = goal_plan.parse_stages(
        _payload(
            {"title": "先做数据", "criteria": ["表结构建好", "字段类型正确"]},
            {"title": "再接接口", "criteria": ["接口能返回数据"]},
        )
    )
    assert [stage["id"] for stage in stages] == ["s1", "s2"]
    assert stages[0]["title"] == "先做数据"
    assert stages[0]["criteria"] == ["表结构建好", "字段类型正确"]
    assert stages[0]["status"] == goal_plan.PENDING
    assert stages[1]["depends_on"] == []


def test_parse_stages_drops_entries_without_a_usable_title():
    stages = goal_plan.parse_stages(
        _payload(
            {"title": "", "criteria": ["没有标题的阶段"]},
            {"criteria": ["整个阶段缺标题"]},
            {"title": "   ", "criteria": ["只有空白"]},
            {"title": "留下的那个"},
        )
    )
    assert len(stages) == 1
    assert stages[0]["title"] == "留下的那个"


def test_parse_stages_resolves_dependencies_by_index_and_by_id():
    stages = goal_plan.parse_stages(
        _payload(
            {"title": "第一步"},
            {"title": "第二步", "depends_on": [0]},
            {"title": "第三步", "depends_on": ["s2"]},
        )
    )
    assert stages[1]["depends_on"] == ["s1"]
    assert stages[2]["depends_on"] == ["s2"]


def test_parse_stages_drops_unknown_and_self_dependencies():
    stages = goal_plan.parse_stages(
        _payload(
            {"title": "第一步", "depends_on": ["s9"]},
            {"title": "第二步", "depends_on": [0]},
        )
    )
    assert stages[0]["depends_on"] == []
    # s2 依赖 s1（合法），s1 的悬空依赖被丢掉后不再成环。
    assert stages[1]["depends_on"] == ["s1"]


def test_parse_stages_breaks_a_dependency_cycle():
    stages = goal_plan.parse_stages(
        _payload(
            {"title": "甲", "depends_on": [1]},
            {"title": "乙", "depends_on": [0]},
        )
    )
    # 砍掉一条入边之后不再成环，阶段本身保留。
    assert len(stages) == 2
    for stage in stages:
        assert stage["id"] not in stage["depends_on"]
    assert goal_plan.ready_stages({"stages": stages}) == ["s1"]


def test_parse_stages_caps_the_stage_count():
    stages = goal_plan.parse_stages(
        _payload(*[{"title": f"阶段{i}"} for i in range(20)]), max_stages=3
    )
    assert len(stages) == 3


def test_parse_stages_accepts_a_json_string_and_survives_junk():
    assert goal_plan.parse_stages('{"stages": [{"title": "从字符串来的"}]}')[0]["title"] == (
        "从字符串来的"
    )
    for junk in (None, 42, [], "不是 json", {"stages": "不是列表"}):
        assert goal_plan.parse_stages(junk) == []


def test_parse_stages_normalizes_criteria():
    stages = goal_plan.parse_stages(
        _payload({"title": "阶段", "criteria": ["  ", "第一条", "第一条", 42, "第二条"]})
    )
    assert stages[0]["criteria"] == ["第一条", "第二条"]


def test_ready_stages_waits_for_dependencies():
    plan = {
        "stages": [
            {"id": "s1", "status": goal_plan.PASSED, "depends_on": []},
            {"id": "s2", "status": goal_plan.PENDING, "depends_on": ["s1"]},
            {"id": "s3", "status": goal_plan.PENDING, "depends_on": ["s2"]},
        ]
    }
    assert goal_plan.ready_stages(plan) == ["s2"]


def test_ready_stages_skips_stages_whose_dependency_is_blocked():
    plan = {
        "stages": [
            {"id": "s1", "status": goal_plan.BLOCKED, "depends_on": []},
            {"id": "s2", "status": goal_plan.PENDING, "depends_on": ["s1"]},
        ]
    }
    assert goal_plan.ready_stages(plan) == []


def test_current_stage_prefers_the_running_one():
    plan = {
        "stages": [
            {"id": "s1", "status": goal_plan.PENDING, "depends_on": []},
            {"id": "s2", "status": goal_plan.RUNNING, "depends_on": []},
        ]
    }
    assert goal_plan.current_stage(plan)["id"] == "s2"


def test_current_stage_falls_back_to_the_first_ready_stage():
    plan = {
        "stages": [
            {"id": "s1", "status": goal_plan.PASSED, "depends_on": []},
            {"id": "s2", "status": goal_plan.PENDING, "depends_on": []},
        ]
    }
    assert goal_plan.current_stage(plan)["id"] == "s2"


def test_set_stage_records_evidence_without_duplicates():
    plan = goal_plan.new_plan("目标")
    plan["stages"] = goal_plan.parse_stages(_payload({"title": "阶段"}))
    assert goal_plan.set_stage(plan, "s1", status=goal_plan.PASSED, evidence=["证据一"]) is True
    goal_plan.set_stage(plan, "s1", status=goal_plan.PASSED, evidence=["证据一", "证据二"])
    stage = goal_plan.stage_by_id(plan, "s1")
    assert stage["evidence"] == ["证据一", "证据二"]
    assert goal_plan.set_stage(plan, "不存在", status=goal_plan.PASSED) is False


def test_plan_status_reflects_the_worst_stage():
    plan = goal_plan.new_plan("目标")
    assert goal_plan.plan_status(plan) == "planning"
    plan["stages"] = goal_plan.parse_stages(_payload({"title": "甲"}, {"title": "乙"}))
    goal_plan.set_stage(plan, "s1", status=goal_plan.PASSED)
    assert goal_plan.plan_status(plan) == "executing"
    goal_plan.set_stage(plan, "s2", status=goal_plan.PASSED)
    assert goal_plan.plan_status(plan) == "passed"
    goal_plan.set_stage(plan, "s2", status=goal_plan.BLOCKED)
    assert goal_plan.plan_status(plan) == "blocked"


def test_plan_summary_counts_each_status():
    plan = goal_plan.new_plan("目标")
    plan["stages"] = goal_plan.parse_stages(_payload({"title": "甲"}, {"title": "乙"}))
    goal_plan.set_stage(plan, "s1", status=goal_plan.PASSED)
    summary = goal_plan.plan_summary(plan)
    assert summary["total"] == 2
    assert summary["passed"] == 1
    assert summary["pending"] == 1


def test_set_limits_ignores_bad_values():
    plan = goal_plan.new_plan("目标")
    goal_plan.set_limits(plan, {"turns": 3, "cost": -1, "seconds": True})
    assert plan["limits"] == {"turns": 3, "cost": 0, "seconds": 0}
    goal_plan.set_limits(plan, {"turns": "五"})
    assert plan["limits"]["turns"] == 3


def test_exceeded_reports_the_first_limit_hit():
    limits = {"turns": 2, "cost": 100, "seconds": 60}
    assert goal_plan.exceeded(limits, turns=1, cost=10, seconds=10) == ""
    assert goal_plan.exceeded(limits, turns=2, cost=10, seconds=10) == "turns"
    assert goal_plan.exceeded(limits, turns=1, cost=100, seconds=10) == "cost"
    assert goal_plan.exceeded(limits, turns=1, cost=10, seconds=60) == "seconds"


def test_exceeded_ignores_zero_limits():
    limits = {"turns": 0, "cost": 0, "seconds": 0}
    assert goal_plan.exceeded(limits, turns=99, cost=999, seconds=999) == ""


def test_render_plan_lists_stages_and_criteria():
    plan = goal_plan.new_plan("目标")
    plan["stages"] = goal_plan.parse_stages(
        _payload({"title": "甲", "criteria": ["甲做完了"]}, {"title": "乙"})
    )
    goal_plan.set_stage(plan, "s1", status=goal_plan.PASSED)
    text = goal_plan.render_plan(plan)
    assert "已通过" in text
    assert "甲做完了" in text
    assert "共 2 个阶段" in text
    assert goal_plan.render_plan(goal_plan.new_plan("空计划")) == ""


def test_persist_writes_the_plan_into_the_event_stream():
    recorder = _Recorder()
    plan = goal_plan.new_plan("目标")
    goal_plan.persist(recorder, plan)
    assert recorder.events[0][0] == "task.goal_plan"
    assert recorder.events[0][1]["plan"]["goal"] == "目标"


def test_restore_reads_the_last_plan_back():
    run_id = "plan-round-trip"
    with SessionLocal() as db:
        db.add(
            RunEvent(
                run_id=run_id,
                seq=1,
                type="task.goal_plan",
                payload={"plan": {"version": 1, "goal": "第一版"}},
            )
        )
        db.add(
            RunEvent(
                run_id=run_id,
                seq=2,
                type="task.goal_plan",
                payload={"plan": {"version": 1, "goal": "第二版"}},
            )
        )
        db.flush()
        restored = goal_plan.restore(db, run_id)
        assert restored["goal"] == "第二版"
        assert goal_plan.restore(db, "没有事件") == {}


@pytest.mark.parametrize("value", [None, "", [], {"stages": []}])
def test_render_plan_tolerates_a_broken_plan(value):
    assert isinstance(goal_plan.render_plan(value), str)

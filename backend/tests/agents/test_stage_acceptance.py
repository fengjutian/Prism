"""阶段自动验收的用例（backlog 230）。

核心是 `decide()`：它是纯函数，把「模型返回的复核结果」收口成阶段判定。
最要紧的分支是「模型说通过，但有条件没有证据覆盖」——那种情况**不能**
放行下一阶段，所以判定必须是 repair / insufficient，而不是 pass。
"""

from __future__ import annotations

from app.services.agents.delivery import stage_acceptance


def _criteria(count: int = 2) -> list[str]:
    return [f"条件{i}" for i in range(1, count + 1)]


def test_pass_requires_every_criterion_to_be_covered():
    outcome = stage_acceptance.decide(
        {"verdict": "pass", "covered": [1, 2], "missing": []},
        criteria=_criteria(2),
    )
    assert outcome["verdict"] == stage_acceptance.VERDICT_PASS
    assert outcome["missing"] == []


def test_a_criterion_without_evidence_downgrades_pass_to_repair():
    outcome = stage_acceptance.decide(
        {"verdict": "pass", "covered": [1], "missing": []},
        criteria=_criteria(2),
    )
    assert outcome["verdict"] == stage_acceptance.VERDICT_REPAIR
    assert outcome["reason"] == "evidence_gap"
    assert "条件2" in outcome["missing"]


def test_missing_items_alone_force_a_repair():
    outcome = stage_acceptance.decide(
        {"verdict": "pass", "covered": [1, 2], "missing": ["没有跑测试"]},
        criteria=_criteria(2),
    )
    assert outcome["verdict"] == stage_acceptance.VERDICT_REPAIR
    assert "没有跑测试" in outcome["missing"]


def test_pass_without_a_coverage_report_is_not_enough():
    """模型没说覆盖了哪几条 → 无从判断，不能放行。"""
    outcome = stage_acceptance.decide(
        {"verdict": "pass", "missing": []},
        criteria=_criteria(2),
    )
    assert outcome["verdict"] == stage_acceptance.VERDICT_INSUFFICIENT
    assert outcome["reason"] == "no_coverage_report"


def test_repair_without_a_gap_is_insufficient():
    outcome = stage_acceptance.decide(
        {"verdict": "repair", "covered": [1, 2], "missing": []},
        criteria=_criteria(2),
    )
    assert outcome["verdict"] == stage_acceptance.VERDICT_INSUFFICIENT
    assert outcome["reason"] == "repair_without_gap"


def test_blocked_stays_blocked_even_with_gaps():
    outcome = stage_acceptance.decide(
        {"verdict": "blocked", "covered": [], "missing": ["需要管理员授权"]},
        criteria=_criteria(2),
    )
    assert outcome["verdict"] == stage_acceptance.VERDICT_BLOCKED
    assert outcome["reason"] == "blocked"
    assert "需要管理员授权" in outcome["missing"]


def test_a_stage_without_criteria_is_insufficient():
    outcome = stage_acceptance.decide({"verdict": "pass", "covered": [1]}, criteria=[])
    assert outcome["verdict"] == stage_acceptance.VERDICT_INSUFFICIENT
    assert outcome["reason"] == "no_criteria"


def test_an_unparsable_verdict_is_insufficient():
    outcome = stage_acceptance.decide({"verdict": "maybe"}, criteria=_criteria(1))
    assert outcome["verdict"] == stage_acceptance.VERDICT_INSUFFICIENT
    assert outcome["reason"] == "invalid_verdict"


def test_covered_indexes_out_of_range_are_ignored():
    outcome = stage_acceptance.decide(
        {"verdict": "pass", "covered": [1, 99, 0, -1, "2"], "missing": []},
        criteria=_criteria(1),
    )
    assert outcome["verdict"] == stage_acceptance.VERDICT_PASS
    assert outcome["covered"] == [1]


def test_missing_items_are_capped_and_trimmed():
    outcome = stage_acceptance.decide(
        {"verdict": "repair", "covered": [], "missing": [f"缺{i}" for i in range(20)]},
        criteria=_criteria(1),
    )
    assert len(outcome["missing"]) <= 6
    assert all(len(item) <= 300 for item in outcome["missing"])


def test_junk_gaps_do_not_break_the_verdict():
    outcome = stage_acceptance.decide(
        {"verdict": "pass", "covered": [1], "missing": [None, 42, "  ", "真的缺了"]},
        criteria=_criteria(1),
    )
    assert outcome["verdict"] == stage_acceptance.VERDICT_REPAIR
    assert outcome["missing"] == ["真的缺了"]

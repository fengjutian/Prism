"""`scripts/check_acceptance.py` 的单测。

门禁本身只判「对不对」，不判「坏掉时会不会红」——这里用临时仓库夹具
逐条验证它真的能抓住那几类漂移：文档状态与清单打架、状态与验收项不自洽、
证据文件缺三要素、口头验收（已验证但没日期）、过时的否定表述。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from check_acceptance import ROOT, run  # type: ignore[import-not-found]

SPEC_DIR = ("docs", "acceptance")
DOC = "docs/features/demo.md"
EVIDENCE = "docs/acceptance/evidence/demo.md"


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _fixture(
    root: Path,
    *,
    status: str = "implemented_pending_env",
    pending: list[dict] | None = None,
    doc_body: str | None = None,
    evidence_body: str | None = None,
    label: str = "真实 KVM 端到端未验证",
    forbidden: list[str] | None = None,
) -> Path:
    """搭一个最小仓库：清单 + 证据 + 一份文档。"""
    pending = (
        pending
        if pending is not None
        else [
            {"id": "real-kvm", "desc": "真实 KVM 上跑通", "state": "pending"},
        ]
    )
    spec = {
        "schema_version": 1,
        "capabilities": [
            {
                "id": "demo",
                "title": "示例能力",
                "status": status,
                "status_label": label,
                "docs": [DOC],
                "evidence": EVIDENCE,
                "pending": pending,
                "forbidden_phrases": forbidden or [],
            },
        ],
    }
    spec_path = root.joinpath(*SPEC_DIR, "spec.json")
    _write(spec_path, json.dumps(spec, ensure_ascii=False, indent=2))
    _write(
        root / DOC,
        doc_body
        if doc_body is not None
        else (
            "# 示例能力\n\n"
            "<!-- acceptance: demo status: implemented_pending_env -->\n"
            "验收状态：**真实 KVM 端到端未验证**（[验收证据](../acceptance/evidence/demo.md)）\n"
        ),
    )
    _write(
        root / EVIDENCE,
        evidence_body
        if evidence_body is not None
        else (
            "# 示例能力 · 验收证据\n\n"
            "## real-kvm · 真实 KVM 上跑通\n\n"
            "- 状态：待验证\n- 原因：没有 KVM 主机\n- 前置：一台 Linux 主机\n"
        ),
    )
    return spec_path


def _problems(root: Path) -> list[str]:
    return [item for _, items in run(root) for item in items]


def test_clean_fixture_passes(tmp_path: Path) -> None:
    _fixture(tmp_path)
    assert _problems(tmp_path) == []


def test_missing_marker_is_caught(tmp_path: Path) -> None:
    _fixture(tmp_path, doc_body="# 示例能力\n\n验收状态：**真实 KVM 端到端未验证**\n")
    problems = _problems(tmp_path)
    assert any("缺少机器标记" in p for p in problems)


def test_status_mismatch_between_doc_and_spec_is_caught(tmp_path: Path) -> None:
    _fixture(
        tmp_path,
        doc_body=(
            "# 示例能力\n\n<!-- acceptance: demo status: implemented -->\n验收状态：**真实 KVM 端到端未验证**\n"
        ),
    )
    problems = _problems(tmp_path)
    assert any("文档写的状态与清单不一致" in p for p in problems)


def test_missing_status_label_is_caught(tmp_path: Path) -> None:
    _fixture(
        tmp_path,
        doc_body=(
            "# 示例能力\n\n<!-- acceptance: demo status: implemented_pending_env -->\n验收状态：**已实现**\n"
        ),
    )
    problems = _problems(tmp_path)
    assert any("没有状态文案" in p for p in problems)


def test_implemented_with_pending_item_is_caught(tmp_path: Path) -> None:
    _fixture(tmp_path, status="implemented")
    problems = _problems(tmp_path)
    assert any("状态是 implemented，但还有待验收项" in p for p in problems)


def test_pending_env_without_pending_item_is_caught(tmp_path: Path) -> None:
    _fixture(tmp_path, status="implemented_pending_env", pending=[])
    problems = _problems(tmp_path)
    assert any("没有任何待验收项" in p for p in problems)


def test_planned_capability_may_have_pending_items(tmp_path: Path) -> None:
    """未动工的能力也要能挂验收项——那正是「做完要验什么」。"""
    _fixture(
        tmp_path,
        status="planned",
        pending=[{"id": "real-kvm", "desc": "真实 KVM 上跑通", "state": "pending"}],
        doc_body=(
            "# 示例能力\n\n"
            "<!-- acceptance: demo status: planned -->\n"
            "验收状态：**真实 KVM 端到端未验证**\n"
        ),
    )
    assert _problems(tmp_path) == []


def test_planned_capability_cannot_claim_verified_item(tmp_path: Path) -> None:
    _fixture(
        tmp_path,
        status="planned",
        pending=[{"id": "real-kvm", "desc": "真实 KVM 上跑通", "state": "verified"}],
        doc_body=(
            "# 示例能力\n\n"
            "<!-- acceptance: demo status: planned -->\n"
            "验收状态：**真实 KVM 端到端未验证**\n"
        ),
        evidence_body=(
            "# 示例能力 · 验收证据\n\n"
            "## real-kvm · 真实 KVM 上跑通\n\n"
            "- 状态：已验证\n- 原因：跑了\n- 前置：主机\n- 验证时间：2026-01-01\n"
        ),
    )
    problems = _problems(tmp_path)
    assert any("验收项却标成了已验证" in p for p in problems)


def test_evidence_must_state_reason_and_precondition(tmp_path: Path) -> None:
    _fixture(
        tmp_path,
        evidence_body=("# 示例能力 · 验收证据\n\n## real-kvm · 真实 KVM 上跑通\n\n- 状态：待验证\n"),
    )
    problems = _problems(tmp_path)
    assert any("缺「原因」" in p for p in problems)
    assert any("缺「前置」" in p for p in problems)


def test_verified_without_date_is_caught(tmp_path: Path) -> None:
    _fixture(
        tmp_path,
        pending=[{"id": "real-kvm", "desc": "真实 KVM 上跑通", "state": "verified"}],
        evidence_body=(
            "# 示例能力 · 验收证据\n\n"
            "## real-kvm · 真实 KVM 上跑通\n\n"
            "- 状态：已验证\n- 原因：跑了\n- 前置：主机\n"
        ),
    )
    problems = _problems(tmp_path)
    assert any("没有验证日期" in p for p in problems)


def test_forbidden_phrase_is_caught(tmp_path: Path) -> None:
    _fixture(
        tmp_path,
        forbidden=["本版不做语义缓存"],
        doc_body=(
            "# 示例能力\n\n"
            "<!-- acceptance: demo status: implemented_pending_env -->\n"
            "验收状态：**真实 KVM 端到端未验证**\n"
            "本版不做语义缓存。\n"
        ),
    )
    problems = _problems(tmp_path)
    assert any("过时的否定表述" in p for p in problems)


def test_real_repo_registry_is_consistent() -> None:
    """本仓自己的清单必须全绿——门禁自己不许是红的。"""
    problems = [item for _, items in run(ROOT) for item in items]
    assert problems == []


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))

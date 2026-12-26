"""Research bundle renderer: three markdown inputs + evidence JSON -> four deliverables."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from app.services.skills_catalog.skill_paths import render_skill_paths
from app.services.tooling.office import evidence as office_evidence

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "docker" / "executor-office" / "evidence" / "render_research_bundle.py"
DOCKERFILE = REPO_ROOT / "docker" / "executor-office" / "Dockerfile"
SKILL = REPO_ROOT / "backend" / "app" / "builtin_skills" / "market-research" / "SKILL.md"


def _load(monkeypatch):
    # 与 `python3 render_research_bundle.py` 的语义对齐：脚本所在目录要进 sys.path，
    # 兄弟模块 render_evidence 才 import 得到（镜像里两者同在 /opt/oaos/evidence/）。
    monkeypatch.syspath_prepend(str(SCRIPT.parent))
    spec = importlib.util.spec_from_file_location("render_research_bundle_script", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_research_bundle_path_is_consistent():
    assert SCRIPT.is_file()
    assert office_evidence.RESEARCH_BUNDLE_SCRIPT in render_skill_paths(
        SKILL.read_text(encoding="utf-8")
    )
    dockerfile = DOCKERFILE.read_text(encoding="utf-8")
    assert office_evidence.RESEARCH_BUNDLE_SCRIPT in dockerfile
    assert "docker/executor-office/evidence/render_research_bundle.py" in dockerfile


def test_research_bundle_produces_four_files(tmp_path: Path, monkeypatch):
    pytest.importorskip("docx")
    pytest.importorskip("openpyxl")
    (tmp_path / "report.md").write_text("# 市场报告\n\n- 结论一 [e-001]\n", encoding="utf-8")
    (tmp_path / "summary.md").write_text("# 摘要\n\n- 一页结论\n", encoding="utf-8")
    (tmp_path / "methodology.md").write_text("查了 3 个来源，排除 1 个。\n", encoding="utf-8")
    (tmp_path / "evidence.json").write_text(
        json.dumps(
            {
                "question": "AI Agent 市场",
                "as_of": "2026-12-06T16:00:00+08:00",
                "items": [
                    {
                        "id": "e-001",
                        "question_id": "q1",
                        "claim": "市场规模约 120 亿元",
                        "source_url": "https://example.com/report",
                        "confidence": "medium",
                        "status": "single_source",
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    output = tmp_path / "output"
    assert (
        _load(monkeypatch).main(
            [
                "--report",
                str(tmp_path / "report.md"),
                "--summary",
                str(tmp_path / "summary.md"),
                "--methodology",
                str(tmp_path / "methodology.md"),
                "--evidence",
                str(tmp_path / "evidence.json"),
                "--out",
                str(output),
            ]
        )
        == 0
    )
    assert (output / "report.docx").is_file()
    assert (output / "evidence.xlsx").is_file()
    assert (output / "summary.docx").is_file()
    assert (output / "methodology.md").is_file()

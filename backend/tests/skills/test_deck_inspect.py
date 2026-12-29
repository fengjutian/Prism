"""Page-budget inspector for pptx deliverables."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from app.services.skills_catalog.skill_paths import render_skill_paths
from app.services.tooling.office.shared import templates as office_templates

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "docker" / "executor-office" / "templates" / "inspect_deck.py"
DOCKERFILE = REPO_ROOT / "docker" / "executor-office" / "Dockerfile"
SKILL = REPO_ROOT / "backend" / "app" / "builtin_skills" / "deck-authoring" / "SKILL.md"


def _load():
    spec = importlib.util.spec_from_file_location("inspect_deck_script", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_inspect_deck_path_is_consistent():
    assert SCRIPT.is_file()
    dockerfile = DOCKERFILE.read_text(encoding="utf-8")
    assert office_templates.DECK_INSPECTION_SCRIPT in render_skill_paths(SKILL.read_text(encoding="utf-8"))
    assert office_templates.DECK_INSPECTION_SCRIPT in dockerfile
    assert "docker/executor-office/templates/inspect_deck.py" in dockerfile


def test_inspect_deck_reports_over_budget_pages(tmp_path: Path):
    pptx = pytest.importorskip("pptx", reason="python-pptx 只在执行器镜像 / 可选依赖里")
    deck = pptx.Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[1])
    slide.shapes.title.text = "这是一个明显超过二十个字符的标题用于触发页面预算告警"
    body = slide.placeholders[1].text_frame
    body.text = "要点一"
    for index in range(6):
        body.add_paragraph().text = f"第 {index} 条要点内容也故意写得很长用于超过二十五字符"
    path = tmp_path / "deck.pptx"
    deck.save(path)

    result = _load().inspect_deck(path)

    assert result["slide_count"] == 1
    assert 1 in result["over_budget_pages"]
    assert result["pages"][0]["bullet_count"] == 7


def test_inspect_deck_separates_missing_notes_from_table_limits(tmp_path: Path):
    pptx = pytest.importorskip("pptx")
    deck = pptx.Presentation()
    for rows, cols, notes in [(8, 6, "  "), (9, 6, "关键结论"), (8, 7, None)]:
        slide = deck.slides.add_slide(deck.slide_layouts[5])
        slide.shapes.add_table(rows, cols, 0, 0, deck.slide_width, deck.slide_height)
        if notes is not None:
            slide.notes_slide.notes_text_frame.text = notes
    path = tmp_path / "tables.pptx"
    deck.save(path)

    result = _load().inspect_deck(path)

    assert result["missing_notes_pages"] == [1, 3]
    assert result["over_budget_pages"] == [2, 3]
    assert result["pages"][1]["notes_chars"] == 4
    assert result["pages"][1]["problems"] == ["table_rows>8"]
    assert result["pages"][2]["problems"] == ["table_columns>6"]

"""Exercise the office image's PowerPoint design engine with real PPTX files."""

import importlib.util
import shutil
from pathlib import Path

import pytest

from app.services.skills_catalog.skill_paths import render_skill_paths
from app.services.tooling.office.shared.templates import DECK_DESIGN_SCRIPT

ROOT = Path(__file__).resolve().parents[3]
OFFICE = ROOT / "docker/executor-office"


@pytest.fixture(scope="module")
def designer():
    pytest.importorskip("pptx")
    spec = importlib.util.spec_from_file_location("design_deck", OFFICE / "templates/design_deck.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_design_script_is_wired():
    skill = ROOT / "backend/app/builtin_skills/deck-authoring/SKILL.md"
    assert DECK_DESIGN_SCRIPT in render_skill_paths(skill.read_text(encoding="utf-8"))
    assert DECK_DESIGN_SCRIPT in (OFFICE / "Dockerfile").read_text(encoding="utf-8")


def test_templates_diagrams_and_image(designer, tmp_path):
    image = pytest.importorskip("PIL.Image")
    path = tmp_path / "portrait.png"
    image.new("RGB", (70, 120), "teal").save(path)
    spec = {
        "slides": [
            {"title": kind, "kind": kind, "items": ["输入", "处理", "交付"], "notes": "说明", "image": str(path)}
            for kind in ("cover", "content", "flow", "timeline", "compare", "image")
        ]
    }
    for theme in designer.THEMES:
        out = tmp_path / f"{theme}.pptx"
        designer.process(designer.build(spec, theme), out)
        deck = designer.Presentation(out)
        assert len(deck.slides) == 6
        assert deck.slides[2].notes_slide.notes_text_frame.text == "说明"
        assert "处理" in [s.text for s in deck.slides[2].shapes if s.has_text_frame]
        picture = next(s for s in deck.slides[5].shapes if s.shape_type == designer.MSO_SHAPE_TYPE.PICTURE)
        assert picture.width / picture.height == pytest.approx(70 / 120, abs=0.001)


def test_scoped_redesign_preserves_other_pages_and_inherited_geometry(designer, tmp_path):
    deck = designer.Presentation()
    for title in ("unchanged", "updated"):
        slide = deck.slides.add_slide(deck.slide_layouts[1])
        slide.shapes.title.text = title
        slide.placeholders[1].text = "Body"
    body = slide.placeholders[1]
    original = body.left, body.top, body.width, body.height
    title = slide.shapes.title
    title.left, title.top = -100, title.top
    out = tmp_path / "new.pptx"
    report = designer.process(deck, out, theme="tech", selected={2})
    result = designer.Presentation(out)
    assert result.slides[0].follow_master_background
    assert not result.slides[1].follow_master_background
    assert report[1]["fixes"] == [f"bounds:{title.shape_id}"]
    body = result.slides[1].placeholders[1]
    assert (body.left, body.top, body.width, body.height) == original


def test_preview_and_auto_repair(designer, tmp_path):
    if not designer.pdfium or not shutil.which("soffice"):
        pytest.skip("Requires PDFium and LibreOffice")
    deck = designer.Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[1])
    slide.shapes.title.text = "Review"
    body = slide.placeholders[1]
    body.width, body.height = body.width, designer.Inches(1.4)
    body.text_frame.auto_size = designer.MSO_AUTO_SIZE.NONE
    body.text = "Testing an intentionally long line of content to test visual overflow on the page. " * 3
    deck.slides.add_slide(deck.slide_layouts[6])
    previews = tmp_path / "preview"
    report = designer.process(deck, tmp_path / "checked.pptx", preview=previews)
    assert len(list(previews.glob("*.png"))) == 2
    assert f"autofit:{body.shape_id}" in report[0]["fixes"]
    assert "blank_or_low_contrast" in report[1]["visual"]

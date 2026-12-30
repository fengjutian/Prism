import io
from zipfile import ZipFile

import pytest
from PIL import Image
from pptx import Presentation

from app.services.tooling.office.deck import deck_delivery, deck_direction, deck_intelligence, deck_pipeline


def test_deck_story():
    for context, arc in [
        ("新人培训", "training"),
        ("董事会", "decision"),
        ("产品发布", "launch"),
        ("学术", "research"),
    ]:
        result = deck_pipeline.run("ppt.storyboard", {"topic": "项目", "occasion": context, "minutes": 6}, None)
        assert result["narrative"] == arc
        assert sum(s["seconds"] for s in result["slides"]) == 360
    assert len(deck_pipeline.run("ppt.template_list", {}, None)["styles"]) >= 8
    args = {
        "slides": [
            {"title": "Start", "text": "Overview"},
            {"title": "Options", "text": "A: one\nB: two\nC: three\nD: four"},
        ],
        "brand": {"style": "consulting"},
    }
    assert deck_pipeline.structured_slides(args)["visual_plan"]["sequence"][-1] == "quadrants"
    deck_pipeline.run("ppt.create_deck", args, None)


def test_deck_image_jobs():
    plan = deck_pipeline.run(
        "ppt.storyboard", {"topic": "Team", "points": ["Product demo"], "language": "en"}, None
    )
    assert [j["asset"] for j in plan["image_jobs"]] == ["page_1", "page_2"]
    assert all(j["tool"] == "media.generate_image" for j in plan["image_jobs"])
    args = deck_direction.assign_assets({"slides": plan["slides"], "brand": {"assets": {"page_2": "real_id"}}})
    image = args["slides"][1]["visual"]
    assert image.pop("asset") == "page_2"
    image["picture"] = "demo.png"
    buf = io.BytesIO()
    Image.new("RGB", (80, 120), "green").save(buf, "PNG")
    _, body = deck_pipeline.run("ppt.create_deck", args, lambda _: buf.getvalue())
    assert any(s.shape_type == 13 for s in Presentation(io.BytesIO(body)).slides[1].shapes)


def test_deck_pagination():
    spec = {"title": "Details", "text": "\n".join(f"Point {i}" for i in range(10)), "seconds": 101}
    pages = deck_pipeline.structured_slides({"slides": [spec]})["slides"]
    assert len(pages) == 4
    assert sum(s["seconds"] for s in pages) == 101
    assert [b["body"] for s in pages for b in s["blocks"]] == spec["text"].splitlines()
    assert len(deck_pipeline.structured_slides({"slides": [spec], "auto_split": False})["slides"]) == 1


def test_deck_audit():
    args = {
        "slides": [
            {"title": "Overview", "text": "Report"},
            {"title": "East", "text": "2026收入：50万元"},
            {"title": "Summary", "text": "2026收入：51万元"},
        ]
    }
    _, body = deck_pipeline.run("ppt.create", args, None)
    pages = [{"score": 100, "content_issues": [], "page": i} for i in range(1, 4)]
    deck_intelligence.audit_deck(Presentation(io.BytesIO(body)), pages, "2026收入：50万元")
    assert pages[1]["evidence"]["matched"] == 1
    assert {i[0] for i in pages[2]["content_issues"]} == {"reference_mismatch", "conflicting_value"}
    report = {"pages": pages, "rendered_pages": 3, "passed": True, "score": 96}
    deck_delivery.gate(report, 3)
    assert (
        not report["passed"]
        and len(report["dimensions"]) == 8
        and sum(report["dimension_weights"].values()) == 100
    )


@pytest.mark.parametrize(
    ("heading", "data", "kind"),
    [
        ("渠道份额", "A: 60%\nB: 40%", "pie"),
        ("渠道份额", "A: 60%\nB: 30%", "column"),
        ("收入", "2025: 30万元\n2026: 40万元", "line"),
    ],
)
def test_deck_score(heading, data, kind):
    slide = {"title": heading, "text": data}
    assert deck_direction.native_visual(slide)["kind"] == kind
    _, body = deck_pipeline.run(
        "ppt.create_deck", {"slides": [{"title": "Report", "text": "Summary"}, slide]}, None
    )
    chart = next(s.chart for s in Presentation(io.BytesIO(body)).slides[1].shapes if s.has_chart)
    assert len(chart.series[0].values) == 2
    rows = [{"page": 2, "content_issues": [], "score": 100}]
    deck_intelligence.audit_deck(Presentation(io.BytesIO(body)), rows, "2025收入：30万元\n2026收入：41万元")
    if kind == "line":
        assert rows[0]["evidence"]["matched"] == 1
        assert rows[0]["content_issues"][0][0] == "reference_mismatch"
    elif kind == "column":
        assert rows[0]["content_issues"][0][0] == "invalid_share"
    assert deck_direction.native_visual({"title": "收入", "text": "A: 1元\nB: 2万元"}) is None


def test_deck_regenerate():
    specs = [{"title": str(i), "text": "A\nB", "design": "rows", "notes": "Keep"} for i in range(4)]
    _, source = deck_pipeline.run("ppt.create_deck", {"slides": specs}, None)
    edits = [{"page": n, "redesign": "steps", "text": "Review\nPublish"} for n in (2, 4)]
    _, output = deck_pipeline.run("ppt.regenerate_slide", {"path": "test.pptx", "edits": edits}, lambda _: source)
    deck = Presentation(io.BytesIO(output))
    assert len(deck.slides) == 4
    with ZipFile(io.BytesIO(source)) as old, ZipFile(io.BytesIO(output)) as new:
        for n in (1, 3):
            part = f"ppt/slides/slide{n}.xml"
            assert old.read(part) == new.read(part)
    for n in (2, 4):
        slide = deck.slides[n - 1]
        assert slide.notes_slide.notes_text_frame.text == "Keep"
        assert "Publish" in [s.text for s in slide.shapes if s.has_text_frame]

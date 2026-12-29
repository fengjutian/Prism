import io

import pytest
from pptx import Presentation
from prism_tools.engines.deck import slide_design

from app.services.tooling.office.deck import deck_composition, deck_pipeline


def create_slides(slides, ratio="16:9"):
    _, data = deck_pipeline.run("ppt.create_deck", {"slides": slides, "aspect_ratio": ratio}, None)
    return Presentation(io.BytesIO(data))


@pytest.mark.parametrize("ratio", ["16:9", "4:3", "16:10"])
def test_native_designs(ratio):
    blocks = [{"heading": "输入", "body": "周三讨论上线日期"}, {"heading": "输出", "body": "上线日期待确认"}]
    slides = [
        {"title": "会议记录", "design": name, "text": "", "blocks": blocks, "notes": "演讲提示"}
        for name in deck_composition.DESIGNS
    ]
    deck = create_slides(slides, ratio)
    for i, slide in enumerate(deck.slides):
        assert slide.notes_slide.notes_text_frame.text == "演讲提示"
        assert slide.shapes.title.text == "会议记录"
        content = " ".join(s.text for s in slide.shapes if s.has_text_frame)
        assert all(b["body"] in content for b in blocks)
        assert not any(
            issue[0] in {"overlap", "outside"} for issue in slide_design.analyze(deck, slide, i + 1)["issues"]
        )
    assert len(deck.slides[1].shapes) == 5


def test_reduce_keeps_source_and_can_be_disabled():
    source = "项目复盘\n演示提纲\n相关资料及说明"
    spec = {"title": "季度回顾", "text": source, "notes": "开场", "design": "cover"}
    deck = create_slides([spec, {**spec, "condense": False}])
    assert deck.slides[0].notes_slide.notes_text_frame.text == "开场\n\n" + source
    assert "演示提纲" not in deck.slides[0].placeholders[1].text
    assert deck.slides[1].notes_slide.notes_text_frame.text == "开场"
    assert "演示提纲" in "".join(s.text for s in deck.slides[1].shapes)


def test_semantic_planning_and_legacy_layout():
    plan = deck_pipeline.run(
        "ppt.storyboard",
        {"topic": "协作", "points": ["会议纪要", "安全边界", "里程碑"], "occasion": "团队培训"},
        None,
    )
    assert plan["design_plan"]["sequence"] == ["cover", "example", "comparison", "timeline", "steps"]
    assert plan["design_plan"]["theme"] == "forest"
    assert sum(s["seconds"] for s in plan["slides"]) == 300
    slide = create_slides([{"title": "A", "text": "a\nb\nc", "layout": "report-standard"}]).slides[0]
    assert slide.placeholders[1].text == "a\nb\nc"

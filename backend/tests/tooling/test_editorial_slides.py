import io

from pptx import Presentation

from app.services.tooling.office.deck import deck_pipeline


def test_legacy_outline_reflow_and_opt_out():
    args = {
        "slides": [
            {"title": "团队协作", "text": "五分钟分享", "layout": "cover-standard"},
            {
                "title": "常见痛点",
                "text": "会后整理：会议\n进度跟踪：周报\n资料整理：归档\n共同点：有原文",
                "layout": "report-standard",
            },
            {
                "title": "会议纪要",
                "text": "输入：团队开会\n输出：跟进任务\n提示词：核对负责人",
                "layout": "sidebar-inset",
                "notes": "Note",
            },
            {
                "title": "行动清单",
                "text": "第一步：选择任务\n第二步：复核\n提醒：不要泄露隐私",
                "layout": "summary-standard",
            },
        ]
    }
    _, body = deck_pipeline.run("ppt.create_deck", args, None)
    deck = Presentation(io.BytesIO(body))
    for s in list(deck.slides)[1:]:
        assert any(h.name == "Takeaway" for h in s.shapes)
    assert len([h for h in deck.slides[1].shapes if not h.has_text_frame]) == 3
    assert deck.slides[2].notes_slide.notes_text_frame.text == "Note"
    assert "不要泄露隐私" in "".join(h.text for h in deck.slides[3].shapes if h.has_text_frame)
    _, original = deck_pipeline.run("ppt.create_deck", {**args, "preserve_layout": True}, None)
    assert all(len(s.shapes) == 2 for s in Presentation(io.BytesIO(original)).slides)

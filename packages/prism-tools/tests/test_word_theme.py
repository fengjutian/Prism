from docx import Document
from docx.shared import Mm

from prism_tools.engines.pro import word_quality, word_studio


def test_theme_repairs_tiny_body_and_margins_per_section():
    doc = Document()
    doc.add_section().page_width = Mm(100)
    word_quality.apply_theme(doc, {"theme": "blue", "family": "宋体", "points": 6, "margin": 2})
    assert [round(s.left_margin.mm) for s in doc.sections] == [20, 2]
    assert [doc.styles[name].font.size.pt for name in ("Normal", "Body Text")] == [11, 11]


def test_design_preserves_body_text_and_existing_chapters():
    doc = Document()
    doc.add_paragraph("一、前言", "Body Text")
    doc.add_heading("会议纪要", 1)
    doc.add_paragraph("一、会议基本信息", "Body Text")
    doc.add_paragraph("二、周五再决定。", "Body Text")
    before = [p.text for p in doc.paragraphs]
    word_quality.apply_theme(doc, {"theme": "blue", "family": "宋体", "points": 12, "margin": 22})
    assert doc.styles["Normal"].font.size.pt == 12
    assert round(doc.sections[0].right_margin.mm) == 22
    assert doc.paragraphs[2].style.name == "Body Text"
    for _ in range(2):
        word_studio.design(doc, doc.styles["Heading 1"].font.color.rgb)
    assert [p.text for p in doc.paragraphs] == before
    assert [p.style.name for p in doc.paragraphs] == ["Body Text", "Heading 1", "Heading 2", "Body Text"]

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


def test_design_places_referenced_table_once():
    doc = Document()
    ref = doc.add_paragraph("下表列出行动项。")
    doc.add_heading("后续计划", 1)
    table = doc.add_table(rows=2, cols=5)
    for cell, label in zip(table.rows[0].cells, ["行动项", "责任人", "期限", "状态", "说明"], strict=True):
        cell.text = label
    word_quality.apply_theme(doc, {"theme": "blue", "family": "宋体", "points": 11, "margin": 20})
    for _ in range(2):
        word_studio.design(doc, doc.styles["Heading 1"].font.color.rgb)
    assert ref._p.getnext() is table._tbl
    assert ref.paragraph_format.keep_with_next
    assert len(table._tbl.xpath("./w:tr/w:trPr/w:tblHeader")) == 1
    assert len(table._tbl.xpath("./w:tr/w:trPr/w:cantSplit")) == 2
    assert table.cell(0, 0).paragraphs[0].runs[0].font.size.pt == 10


def test_design_leaves_unrelated_table_in_place():
    doc = Document()
    doc.add_paragraph("下表列出行动项。")
    heading = doc.add_heading("附录", 1)
    table = doc.add_table(rows=2, cols=3)
    for cell, label in zip(table.rows[0].cells, ["月份", "收入", "成本"], strict=True):
        cell.text = label
    word_quality.apply_theme(doc, {"theme": "blue", "family": "宋体", "points": 11, "margin": 20})
    word_studio.design(doc, doc.styles["Heading 1"].font.color.rgb)
    assert heading._p.getnext() is table._tbl
    assert not table._tbl.xpath("./w:tr/w:trPr/w:tblHeader")


def test_design_matches_reversed_tables_and_keeps_label_with_details():
    doc = Document()
    doc.add_heading("纪要", 1)
    label = doc.add_paragraph("已决定事项：", "Body Text")
    actions = doc.add_paragraph("下表列出行动项。")
    doc.add_heading("预算", 1)
    costs = doc.add_paragraph("下表列出费用。")
    doc.add_heading("说明", 1)
    tables = []
    for key in ("费用", "行动项"):
        table = doc.add_table(rows=2, cols=3)
        tables.append(table)
        for cell, value in zip(table.rows[0].cells, [key, "责任人", "状态"], strict=True):
            cell.text = value
    word_quality.apply_theme(doc, {"theme": "blue", "family": "宋体", "points": 11, "margin": 20})
    for _ in range(2):
        word_studio.design(doc, doc.styles["Heading 1"].font.color.rgb)
    assert costs._p.getnext() is tables[0]._tbl
    assert actions._p.getnext() is tables[1]._tbl
    assert label.runs[0].bold and label.paragraph_format.keep_with_next


def test_design_preserves_ambiguous_tables():
    doc = Document()
    ref = doc.add_paragraph("下表列出费用。")
    heading = doc.add_heading("其他事项", 1)
    for key in ("差旅", "设备"):
        table = doc.add_table(rows=2, cols=3)
        for cell, value in zip(table.rows[0].cells, [key, "费用", "状态"], strict=True):
            cell.text = value
    word_quality.apply_theme(doc, {"theme": "blue", "family": "宋体", "points": 11, "margin": 20})
    word_studio.design(doc, doc.styles["Heading 1"].font.color.rgb)
    assert ref._p.getnext() is heading._p
    assert not doc.element.body.xpath(".//w:tblHeader")


def test_balance_columns_preserves_total_width_and_custom_layouts():
    doc = Document()
    table = doc.add_table(rows=3, cols=3)
    table.cell(0, 0).text = "说明"
    table.cell(1, 0).text = "需要详细说明的验收标准和完成证据"
    table.cell(1, 1).text = "完成"
    total = sum(c.width for c in table.columns)
    word_studio._balance_columns(table)
    widths = [c.width for c in table.columns]
    assert widths[0] > widths[1] >= Mm(15)
    assert sum(widths) == total
    assert all([cell.width for cell in row.cells] == widths for row in table.rows)
    word_studio._balance_columns(table)
    assert [c.width for c in table.columns] == widths

    for case in ("fixed", "custom", "merged", "nested"):
        other = doc.add_table(rows=3, cols=3)
        other.cell(1, 0).text = "详细说明" * 8
        if case == "fixed":
            other.autofit = False
        elif case == "custom":
            other.cell(2, 1).width = Mm(25)
        elif case == "merged":
            other.cell(0, 0).merge(other.cell(0, 1))
        else:
            other.cell(2, 2).add_table(rows=1, cols=1)
        original = other._tbl.xml
        word_studio._balance_columns(other)
        assert other._tbl.xml == original

from io import BytesIO

import pytest
from docx import Document
from docx.shared import Pt
from prism_tools.engines.advanced import advanced_office
from prism_tools.engines.local import local_office
from prism_tools.engines.pro import word_reports

BODY = "## 复测安排\n\n下表列出行动项。\n\n| 任务 | 负责人 |\n| --- | --- |\n| 退款规则复测 | 小陈 |"


@pytest.mark.parametrize("entry", ["create", "markdown", "official", "technical", "research", "contract", "bid"])
def test_generated_layout_survives_round_trip(entry):
    if entry == "create":
        data = local_office.word("create", {"title": "评审", "text": BODY}, None)[1]
    elif entry == "markdown":
        data = advanced_office.convert("markdown_word", {}, [BODY.encode()])[1]
    else:
        source = word_reports.process("create_report", {"report_type": entry, "title": "评审"}, [])[1]
        args = {"chapter_number": 1, "chapter_title": "执行要求", "chapter_body": BODY}
        data = word_reports.process("write_chapter", args, [source])[1]
    doc = Document(BytesIO(data))
    intro = next(p for p in doc.paragraphs if p.text.startswith("下表"))
    assert intro.paragraph_format.keep_with_next
    assert intro._p.getnext() is doc.tables[0]._tbl
    assert doc.styles["Heading 2"].paragraph_format.keep_together
    assert doc.styles["List Bullet"].paragraph_format.space_after == Pt(3)
    table = doc.tables[0]
    assert table.cell(1, 1).text == "小陈"
    assert table.cell(1, 1).paragraphs[0].style.font.size == Pt(10)
    assert table.cell(0, 0)._tc.xpath("./w:tcPr/w:shd/@w:fill") == [str(doc.styles["Heading 1"].font.color.rgb)]


def test_append_to_external_document_keeps_spacing_and_blank_lines():
    doc = Document()
    doc.styles["Normal"].paragraph_format.line_spacing = 2
    original = local_office._save(doc, "docx")[1]
    data = local_office.word("append", {"text": "甲\n\n乙"}, original)[1]
    result = Document(BytesIO(data))
    assert [p.text for p in result.paragraphs] == ["甲", "", "乙"]
    assert result.styles["Normal"].paragraph_format.line_spacing == 2

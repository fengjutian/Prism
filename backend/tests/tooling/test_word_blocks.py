import shutil
from io import BytesIO

import pytest
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Pt
from PIL import Image
from prism_tools.engines.advanced import advanced_office
from prism_tools.engines.local import local_office
from prism_tools.engines.pro import pro_documents, word_front, word_quality, word_reports

TABLE = "| 指标及统计口径 | 数量 |\n| --- | ---: |\n| 甲\\|乙 | 123 |"
SOURCE = (
    "## 范围\n正文**重点**和*说明*\n- 任务\n3. 事项\n4. 复核\n" + TABLE + "\n> 注释\n```py\n## literal\n- x\n```"
)


@pytest.mark.parametrize("entry", ["create", "append", "markdown_word", "chapter"])
def test_word_blocks(entry):
    if entry == "markdown_word":
        data = advanced_office.convert(entry, {}, [SOURCE.encode()])[1]
    elif entry == "chapter":
        original = word_reports.process("create_report", {"title": "报告", "report_type": "technical"}, [])[1]
        data = word_reports.process(
            "write_chapter", {"chapter_number": 1, "chapter_title": "引言", "chapter_body": SOURCE}, [original]
        )[1]
        assert word_reports.process("report_status", {}, [data])["next_number"] == 2
    else:
        original = (
            None if entry == "create" else local_office.word("create", {"title": "主题", "text": ""}, None)[1]
        )
        data = local_office.word(entry, {"title": "主题", "text": SOURCE}, original)[1]
    doc = Document(BytesIO(data))
    blocks = list(doc.iter_inner_content())
    start = next(i for i, p in enumerate(blocks) if getattr(p, "text", None) == "范围")
    heading, body, item, first, second, table, quote, code = blocks[start : start + 8]
    assert heading.style.name == "Heading 2" and heading.paragraph_format.keep_with_next
    assert body.text == "正文重点和说明" and body.runs[1].bold and body.runs[-1].italic
    assert item.style.name == "List Bullet"
    key = first._p.pPr.numPr.numId.val
    assert key == second._p.pPr.numPr.numId.val
    assert doc.part.numbering_part.element.xpath(f"./w:num[@w:numId='{key}']//w:startOverride/@w:val") == ["3"]
    assert table.rows[0]._tr.xpath("./w:trPr/w:tblHeader")
    assert table.cell(1, 0).text == "甲|乙"
    assert table.cell(1, 1).paragraphs[0].alignment == WD_ALIGN_PARAGRAPH.RIGHT
    assert table.columns[0].width > table.columns[1].width
    assert quote.style.name == "Quote"
    assert code.text == "## literal\n- x"


def test_table_only_chapter_is_complete_and_cannot_be_overwritten():
    doc = word_reports._create({"title": "报告", "report_type": "bid"})
    args = {"chapter_number": 1, "chapter_title": "报价", "chapter_body": TABLE}
    word_reports._write(doc, args)
    assert word_reports._status(doc)["next_number"] == 2
    with pytest.raises(ValueError):
        word_reports._write(doc, args)


def test_append_preserves_template_and_literals():
    doc = Document()
    doc.styles["Normal"].font.size = Pt(16)
    doc.add_paragraph("原稿")
    doc.styles["List Bullet"].delete()
    source = local_office._save(doc, "docx")[1]
    result = local_office.word("append", {"text": "- 保留\nA | B\nplain text\n```\n# raw"}, source)[1]
    out = Document(BytesIO(result))
    assert out.styles["Normal"].font.size == Pt(16)
    assert [p.text for p in out.paragraphs] == ["原稿", "- 保留", "A | B", "plain text", "```\n# raw"]


@pytest.mark.skipif(not shutil.which("soffice") or not word_quality.advanced_media.pymupdf, reason="No renderer")
def test_layout_check_detects_literal_headings():
    doc = Document()
    doc.add_paragraph("## Heading")
    body = local_office._save(doc, "docx")[1]
    result = word_quality.publish("layout_check", {}, body)
    assert "possible_markdown_residue" in result["findings"][0]["issues"]
    fixed = local_office.word("create", {"title": "Report", "text": "## Heading\nExample"}, None)[1]
    assert word_quality.publish("layout_check", {}, fixed)["flagged_pages"] == 0


@pytest.mark.parametrize("kind", ["technical", "bid", "research", "contract", "official"])
def test_report_cover(kind):
    doc = word_reports._create({"title": "项目评审", "report_type": kind})
    assert doc.paragraphs[0].text == "项目评审"
    if kind in {"contract", "official"}:
        assert not word_front.has_toc(doc)
        return
    assert doc.sections[0].different_first_page_header_footer
    word_reports._write(doc, {"chapter_title": "新版标题", "chapter_number": 1, "chapter_body": "正文"})
    p = next(p for p in doc.paragraphs if p.style.name == "Prism Contents")
    assert "新版标题" in p.text
    assert len(doc.element.xpath(".//w:bookmarkStart")) == len(word_reports.TEMPLATES[kind][3])
    data = local_office._save(doc, "docx")[1]
    assert pro_documents.word("toc", {}, [data])[1] == data
    assert word_front.has_toc(Document(BytesIO(data)))


def test_figure_anchor_and_caption():
    doc = Document()
    doc.add_paragraph("{{picture:图 1 业务流程}}")
    doc.add_paragraph("下一节")
    doc.add_paragraph("{{picture}}")
    buf = BytesIO()
    Image.new("RGB", (100, 400), "white").save(buf, "PNG")
    data = local_office._save(doc, "docx")[1]
    result = advanced_office.word("picture", {}, [data, buf.getvalue()])[1]
    out = Document(BytesIO(result))
    assert [p.text for p in out.paragraphs] == ["", "图 1 业务流程", "下一节", "{{picture}}"]
    assert out.paragraphs[0].paragraph_format.keep_with_next
    assert out.paragraphs[1].style.name == "Caption"
    shape = out.inline_shapes[0]
    assert shape.height == pytest.approx(4 * shape.width, abs=4)
    assert shape.height.inches <= 8.01
    assert shape._inline.docPr.get("descr") == "图 1 业务流程"


@pytest.mark.skipif(not shutil.which("soffice") or not word_quality.advanced_media.pymupdf, reason="No renderer")
def test_pdf_contents_pages():
    doc = word_reports._create({"title": "Annual review", "report_type": "technical"})
    for i in range(1, 6):
        word_reports._write(
            doc, {"chapter_number": i, "chapter_title": f"Section {i}", "chapter_body": "Body text"}
        )
    for p in doc.paragraphs:
        if p.style.name == "Heading 1":
            p.paragraph_format.page_break_before = True
    source = local_office._save(doc, "docx")[1]
    pdf = word_quality.publish("export_pdf", {}, source)[1]
    with word_quality.advanced_media.pymupdf.open(stream=pdf, filetype="pdf") as pages:
        assert len(pages) == 7
        contents = "".join(pages[1].get_text().replace(".", "").split())
        for i in range(1, 6):
            assert f"Section{i}{i + 2}" in contents
            assert f"Section{i}" in "".join(pages[i + 1].get_text().split())
    assert word_front.has_toc(Document(BytesIO(source)))

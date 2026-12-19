"""二进制文档 ↔ Markdown 转换器。

盯的是两件不同的事：

1. **纯逻辑**（不需要 python-docx）：扩展名解析、注册表行为、依赖缺失时的降级。
   后端进程没装 python-docx 时这些用例**必须照样通过**——降级路径不能靠
   「反正装了」蒙混过去。
2. **真实往返**（需要 python-docx）：docx → Markdown → docx 之后，标题、列表、
   表格这些结构还在；Markdown → docx → Markdown 之后，标题和列表不丢。
"""

from __future__ import annotations

import io

import pytest

from app.services.artifacts import doc_edit
from app.services.artifacts.doc_edit import (
    DocConversionError,
    get_doc_converter,
    markdown_to_document,
    preview_markdown,
    supported_extensions,
)

requires_docx = pytest.mark.skipif(not doc_edit.docx_available(), reason="python-docx 未安装，跳过真实转换用例")


@pytest.fixture
def registry_guard():
    """注册表是模块级全局——测试里注册假转换器后要还原，避免污染其它用例。"""
    snapshot = dict(doc_edit._CONVERTERS)
    try:
        yield
    finally:
        doc_edit._CONVERTERS.clear()
        doc_edit._CONVERTERS.update(snapshot)


def _fake_converter() -> None:
    """注册一个假的转换器（扩展名 "xyz"）。"""

    @doc_edit.register_doc_converter(extensions=("XYZ",))
    class FakeConverter:
        @staticmethod
        def to_markdown(data: bytes) -> str:
            return "fake-markdown"

        @staticmethod
        def from_markdown(markdown: str) -> bytes:
            return markdown.encode("utf-8")


# ---------------------------------------------------------------------------
# 注册表
# ---------------------------------------------------------------------------


def test_registered_converter_is_found_by_extension(registry_guard):
    _fake_converter()

    converter = get_doc_converter("report.xyz")

    assert converter is not None
    assert converter.extensions == ("xyz",)
    assert converter.language == "markdown"
    assert converter.to_markdown(b"") == "fake-markdown"
    assert converter.from_markdown("hi") == b"hi"


def test_extension_lookup_is_case_insensitive(registry_guard):
    """注册时转小写，查找时也转小写——`.DOCX` 和 `report.docx` 等价。"""
    _fake_converter()

    assert get_doc_converter("report.XyZ") is not None
    assert get_doc_converter("report.xyz") is not None
    assert get_doc_converter("dir/sub/report.XYZ") is not None


def test_unknown_extension_has_no_converter():
    assert get_doc_converter("report.pdf") is None
    assert get_doc_converter("report") is None
    assert get_doc_converter("") is None


def test_registered_extension_appears_in_listings(registry_guard):
    _fake_converter()

    assert "xyz" in doc_edit.editable_doc_extensions()
    assert "xyz" in supported_extensions()
    assert doc_edit.is_editable_doc("report.xyz")


def test_docx_is_registered_for_the_docx_extension():
    """docx 转换器一直在注册表里——只是依赖没装时才「不可用」。"""
    assert "docx" in doc_edit.editable_doc_extensions()


# ---------------------------------------------------------------------------
# 依赖缺失时的降级
# ---------------------------------------------------------------------------


def test_missing_docx_dependency_degrades_instead_of_raising(monkeypatch):
    """后端进程没装 python-docx 时：返回 None，不抛异常。"""
    monkeypatch.setattr(doc_edit, "_DOCX_AVAILABLE", False)

    assert doc_edit.docx_available() is False
    assert get_doc_converter("report.docx") is None
    assert preview_markdown(b"whatever", "report.docx") is None
    assert markdown_to_document("# x", "report.docx") is None
    assert doc_edit.is_previewable("report.docx") is False
    # 扩展名本身还在注册表里，只是当前不可用。
    assert "docx" in doc_edit.editable_doc_extensions()
    assert "docx" not in supported_extensions()


def test_supported_extensions_follow_the_dependency(monkeypatch):
    monkeypatch.setattr(doc_edit, "_DOCX_AVAILABLE", False)
    assert "docx" not in supported_extensions()

    monkeypatch.setattr(doc_edit, "_DOCX_AVAILABLE", True)
    assert "docx" in supported_extensions()
    assert doc_edit.docx_available() is True
    assert get_doc_converter("report.docx") is not None


def test_unsupported_format_returns_none():
    assert preview_markdown(b"%PDF-1.4", "report.pdf") is None
    assert markdown_to_document("# x", "report.pdf") is None


# ---------------------------------------------------------------------------
# docx 往返（需要 python-docx）
# ---------------------------------------------------------------------------


@requires_docx
def test_docx_round_trip_keeps_heading_and_table():
    import docx

    document = docx.Document()
    document.add_heading("季度报告", level=1)
    document.add_paragraph("正文段落。")
    table = document.add_table(rows=2, cols=2)
    table.rows[0].cells[0].text = "指标"
    table.rows[0].cells[1].text = "数值"
    table.rows[1].cells[0].text = "营收"
    table.rows[1].cells[1].text = "1234"
    buffer = io.BytesIO()
    document.save(buffer)

    markdown = preview_markdown(buffer.getvalue(), "report.docx")

    assert markdown is not None
    assert "# 季度报告" in markdown
    assert "正文段落。" in markdown
    assert "| 指标 | 数值 |" in markdown
    assert "| 营收 | 1234 |" in markdown

    payload = markdown_to_document(markdown, "report.docx")

    assert payload is not None
    reread = docx.Document(io.BytesIO(payload))
    styles = [paragraph.style.name for paragraph in reread.paragraphs]
    assert "Heading 1" in styles
    assert len(reread.tables) == 1
    assert reread.tables[0].rows[1].cells[1].text == "1234"


@requires_docx
def test_markdown_survives_docx_round_trip():
    """Markdown → docx → Markdown 不丢标题和列表。"""
    markdown = "# 标题\n\n- 项目一\n- 项目二\n\n1. 第一步\n2. 第二步\n\n正文 **粗体** 与 *斜体*"

    payload = markdown_to_document(markdown, "note.docx")
    assert payload is not None

    out = preview_markdown(payload, "note.docx")

    assert out is not None
    assert "# 标题" in out
    assert "- 项目一" in out
    assert "- 项目二" in out
    assert "1. 第一步" in out
    assert "1. 第二步" in out
    assert "**粗体**" in out
    assert "*斜体*" in out


@requires_docx
def test_quote_and_code_block_are_preserved():
    markdown = "> 引用内容\n\n```python\nprint('hi')\n```"

    payload = markdown_to_document(markdown, "snippet.docx")
    assert payload is not None

    out = preview_markdown(payload, "snippet.docx")

    assert out is not None
    assert "> 引用内容" in out
    assert "print('hi')" in out


@requires_docx
def test_code_block_is_written_as_monospace_paragraphs():
    import docx

    payload = markdown_to_document("```\ncode()\n```", "snippet.docx")
    assert payload is not None

    document = docx.Document(io.BytesIO(payload))
    fonts = {run.font.name for paragraph in document.paragraphs for run in paragraph.runs}

    assert "Consolas" in fonts


@requires_docx
def test_empty_file_becomes_empty_markdown():
    """0 字节文件（工作区里新建的空文件）不是损坏文件。"""
    assert preview_markdown(b"", "empty.docx") == ""
    assert preview_markdown(b"   \n", "empty.docx") == ""


@requires_docx
def test_broken_document_raises_conversion_error():
    """内容坏了要报错——不能静默返回空串，那会被当成「文档是空的」。"""
    with pytest.raises(DocConversionError):
        preview_markdown(b"definitely not a zip package", "broken.docx")


requires_pptx = pytest.mark.skipif(not doc_edit.pptx_available(), reason="python-pptx 未安装，跳过 PPT 预览用例")


@requires_pptx
def test_pptx_preview_renders_titles_tables_and_bullets():
    from pptx import Presentation
    from pptx.util import Inches

    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[1])
    slide.shapes.title.text = "季度汇报"
    body = slide.placeholders[1].text_frame
    body.text = "营收增长"
    body.add_paragraph().text = "成本下降"
    slide.shapes.add_table(2, 2, Inches(1), Inches(4), Inches(4), Inches(1.5))
    table = slide.shapes[-1].table
    table.cell(0, 0).text = "指标"
    table.cell(0, 1).text = "数值"
    table.cell(1, 0).text = "营收"
    table.cell(1, 1).text = "1234"
    buffer = io.BytesIO()
    presentation.save(buffer)

    markdown = preview_markdown(buffer.getvalue(), "deck.pptx")

    assert markdown is not None
    assert "## Slide 1" in markdown
    assert "### 季度汇报" in markdown
    assert "营收增长" in markdown
    assert "| 指标 | 数值 |" in markdown
    assert "| 营收 | 1234 |" in markdown


@requires_pptx
def test_pptx_is_preview_only_not_markdown_writeback():
    assert get_doc_converter("deck.pptx") is not None
    with pytest.raises(DocConversionError):
        markdown_to_document("## Slide 1", "deck.pptx")

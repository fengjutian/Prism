"""Office 扩展格式：旧版 .xls 与 DOCX 内嵌 altChunk。"""

from __future__ import annotations

import io
import zipfile

import xlrd

from app.services.knowledge_base.parsing import extract_text, is_supported_filename

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
CT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"


class _FakeSheet:
    name = "预算"
    nrows = 2
    ncols = 2

    def cell_value(self, row: int, col: int) -> object:
        cells: tuple[tuple[object, ...], ...] = (("项目", "金额"), ("差旅", 1200))
        return cells[row][col]


class _FakeWorkbook:
    def sheets(self):
        return [_FakeSheet()]

    def release_resources(self) -> None:
        pass


def test_legacy_xls_is_supported_and_parsed(monkeypatch):
    assert is_supported_filename("old.xls")
    monkeypatch.setattr(xlrd, "open_workbook", lambda **_kwargs: _FakeWorkbook())
    text = extract_text("old.xls", b"fake-ole-bytes")
    assert "# 预算" in text
    assert "项目\t金额" in text
    assert "差旅\t1200" in text


def test_legacy_doc_remains_unsupported():
    assert not is_supported_filename("old.doc")


def _docx_with_alt_chunk(
    *,
    target: str = "alt.html",
    target_mode: str | None = None,
    html_body: str = "<p>嵌入的 HTML 内容</p>",
) -> bytes:
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<Types xmlns="{CT_NS}">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Default Extension="html" ContentType="text/html"/>'
        '<Override PartName="/word/document.xml"'
        ' ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        "</Types>"
    )
    package_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<Relationships xmlns="{PKG_NS}">'
        f'<Relationship Id="rId1" Type="{R_NS}/officeDocument" Target="word/document.xml"/>'
        "</Relationships>"
    )
    document_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<Relationships xmlns="{PKG_NS}">'
        f'<Relationship Id="rIdAlt" Type="{R_NS}/aFChunk" Target="{target}"'
        + (f' TargetMode="{target_mode}"' if target_mode else "")
        + "/></Relationships>"
    )
    document_body = (
        "<w:p><w:r><w:t>正文之前</w:t></w:r></w:p>"
        '<w:altChunk xmlns:r="' + R_NS + '" r:id="rIdAlt"/>'
        "<w:p><w:r><w:t>正文之后</w:t></w:r></w:p>"
    )
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{W_NS}"><w:body>{document_body}</w:body></w:document>'
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", content_types)
        archive.writestr("_rels/.rels", package_rels)
        archive.writestr("word/document.xml", document)
        archive.writestr("word/_rels/document.xml.rels", document_rels)
        if target_mode != "External":
            archive.writestr("word/" + target, html_body)
    return buffer.getvalue()


def test_docx_alt_chunk_html_text_is_included_in_order():
    text = extract_text("chunk.docx", _docx_with_alt_chunk())
    before = text.index("正文之前")
    embedded = text.index("嵌入的 HTML 内容")
    after = text.index("正文之后")
    assert before < embedded < after


def test_docx_alt_chunk_external_target_is_not_read():
    data = _docx_with_alt_chunk(target="http://example.com/alt.html", target_mode="External")
    text = extract_text("chunk.docx", data)
    assert "正文之前" in text
    assert "正文之后" in text
    assert "嵌入的 HTML 内容" not in text

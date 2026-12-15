"""Office 文档解析：docx / xlsx / pptx。

解析实现用 python-docx / openpyxl / python-pptx（见 `app/services/knowledge_base/office_parsing.py`），
所以这里的夹具必须是**能被这两个库真正打开**的 OOXML 包——
早期版本用手写的最小 OOXML，python-docx 根本打不开（缺 content types 与关系部件），
于是「测试通过了」和「解析器能处理真实文档」是两回事。

夹具在测试里现生成，不留二进制文件——这样「文件长什么样」是看得见的。
"""

from __future__ import annotations

import io
import shutil
import struct
import subprocess
import zipfile
from pathlib import Path

import pytest

from app.core.errors import AppError
from app.services.knowledge_base.office_parsing import _ppt_record_text
from app.services.knowledge_base.parsing import extract_text

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
S_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
CT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
MC_NS = "http://schemas.openxmlformats.org/markup-compatibility/2006"


# ---------------------------------------------------------------------------
# docx 夹具
# ---------------------------------------------------------------------------


def _docx(body_xml: str) -> bytes:
    """生成一个能被 python-docx 打开的最小 docx 包。

    「最小」不等于「随便写个 zip」：OOXML 包至少要有 content types、
    包级关系和文档部件，缺一个 python-docx 就打不开。
    """
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<Types xmlns="{CT_NS}">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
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
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{W_NS}" xmlns:mc="{MC_NS}"><w:body>{body_xml}</w:body></w:document>'
    )

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", content_types)
        archive.writestr("_rels/.rels", package_rels)
        archive.writestr("word/document.xml", document)
    return buffer.getvalue()


def _paragraph(text: str) -> str:
    return f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>"


def _table(rows: list[list[str]]) -> str:
    parts = ["<w:tbl>"]
    for row in rows:
        parts.append("<w:tr>")
        for cell in row:
            parts.append(f"<w:tc>{_paragraph(cell)}</w:tc>")
        parts.append("</w:tr>")
    parts.append("</w:tbl>")
    return "".join(parts)


# ---------------------------------------------------------------------------
# xlsx 夹具
# ---------------------------------------------------------------------------


def _xlsx(
    sheets: list[tuple[str, list[list[str]]]],
    shared: list[str] | None = None,
) -> bytes:
    """生成一个能被 openpyxl 打开的最小 xlsx 包。

    `sheets`: [(工作表名, [[单元格文本, ...], ...])]
    单元格值以 `s:<索引>` 表示共享字符串，`inline:<文本>` 表示内联字符串，
    其余按数字处理。
    """
    shared = shared or []
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<Types xmlns="{CT_NS}">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml"'
        ' ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        + "".join(
            f'<Override PartName="/xl/worksheets/sheet{index}.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            for index in range(1, len(sheets) + 1)
        )
        + (
            '<Override PartName="/xl/sharedStrings.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>'
            if shared
            else ""
        )
        + "</Types>"
    )
    package_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<Relationships xmlns="{PKG_NS}">'
        f'<Relationship Id="rId1" Type="{R_NS}/officeDocument" Target="xl/workbook.xml"/>'
        "</Relationships>"
    )
    workbook = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<workbook xmlns="{S_NS}" xmlns:r="{R_NS}"><sheets>'
        + "".join(
            f'<sheet name="{name}" sheetId="{index}" r:id="rId{index}"/>'
            for index, (name, _) in enumerate(sheets, start=1)
        )
        + "</sheets></workbook>"
    )
    workbook_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<Relationships xmlns="{PKG_NS}">'
        + "".join(
            f'<Relationship Id="rId{index}" Type="{R_NS}/worksheet" Target="worksheets/sheet{index}.xml"/>'
            for index in range(1, len(sheets) + 1)
        )
        + "</Relationships>"
    )

    def cell_xml(reference: str, value: str) -> str:
        if value.startswith("s:"):
            return f'<c r="{reference}" t="s"><v>{value[2:]}</v></c>'
        if value.startswith("inline:"):
            return f'<c r="{reference}" t="inlineStr"><is><t>{value[6:]}</t></is></c>'
        if value.startswith("raw:"):
            return value[4:]
        return f'<c r="{reference}"><v>{value}</v></c>'

    worksheet_files: dict[str, bytes] = {}
    for index, (_, rows) in enumerate(sheets, start=1):
        cell_rows: list[str] = []
        for row_index, row in enumerate(rows, start=1):
            cells = "".join(
                cell_xml(f"{chr(ord('A') + column)}{row_index}", value) for column, value in enumerate(row)
            )
            cell_rows.append(f'<row r="{row_index}">{cells}</row>')
        worksheet_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<worksheet xmlns="{S_NS}"><sheetData>{"".join(cell_rows)}</sheetData></worksheet>'
        )
        worksheet_files[f"xl/worksheets/sheet{index}.xml"] = worksheet_xml.encode()

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", content_types)
        archive.writestr("_rels/.rels", package_rels)
        archive.writestr("xl/workbook.xml", workbook)
        archive.writestr("xl/_rels/workbook.xml.rels", workbook_rels)
        for name, payload in worksheet_files.items():
            archive.writestr(name, payload)
        if shared:
            archive.writestr(
                "xl/sharedStrings.xml",
                (
                    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                    f'<sst xmlns="{S_NS}" count="{len(shared)}" uniqueCount="{len(shared)}">'
                    + "".join(f"<si><t>{text}</t></si>" for text in shared)
                    + "</sst>"
                ),
            )
    return buffer.getvalue()


# ---------------------------------------------------------------------------
# docx
# ---------------------------------------------------------------------------


def test_docx_paragraphs_are_extracted():
    data = _docx(_paragraph("第一段正文") + _paragraph("第二段正文"))
    text = extract_text("report.docx", data)

    assert "第一段正文" in text
    assert "第二段正文" in text


def test_docx_table_rows_are_tab_separated():
    """表格按行保留——把单元格拆成独立行会丢掉「指标/数值」的对应关系。"""
    data = _docx(_table([["指标", "数值"], ["营收", "1234"]]))
    text = extract_text("report.docx", data)

    assert "指标\t数值" in text
    assert "营收\t1234" in text


def test_docx_empty_paragraphs_are_skipped():
    """空段落不该让整篇文档解析失败（真实文档里到处是空行）。"""
    data = _docx(_paragraph("") + _paragraph("有内容") + _paragraph(""))
    text = extract_text("report.docx", data)

    assert "有内容" in text


def test_docx_fallback_content_is_not_duplicated():
    """mc:Fallback 是 mc:Choice 的重复副本——抽出来只能有一份。"""
    body = (
        "<w:p><mc:AlternateContent>"
        '<mc:Choice Requires="w14"><w:r><w:t>正文内容</w:t></w:r></mc:Choice>'
        "<mc:Fallback><w:r><w:t>正文内容</w:t></w:r></mc:Fallback>"
        "</mc:AlternateContent></w:p>"
    )
    text = extract_text("report.docx", _docx(body))

    assert text.count("正文内容") == 1


def test_docx_without_document_xml_is_rejected():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", b"<Types/>")
    with pytest.raises(AppError) as excinfo:
        extract_text("broken.docx", buffer.getvalue())
    assert excinfo.value.status_code == 422


def test_zip_bomb_is_rejected():
    """压缩包很小、解压后很大——只看压缩包大小挡不住。"""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", b"0" * (40 * 1024 * 1024))
    with pytest.raises(AppError) as excinfo:
        extract_text("bomb.docx", buffer.getvalue())
    assert excinfo.value.status_code == 413


# ---------------------------------------------------------------------------
# xlsx
# ---------------------------------------------------------------------------


def test_xlsx_shared_strings_and_numbers_are_extracted():
    data = _xlsx(
        [("数据", [["s:0", "s:1"], ["inline:螺丝", "42"]])],
        ["名称", "数量"],
    )
    text = extract_text("sheet.xlsx", data)

    assert "数据" in text
    assert "名称\t数量" in text
    assert "螺丝\t42" in text


def test_xlsx_sheet_order_is_preserved():
    data = _xlsx([("第一页", [["inline:a"]]), ("第二页", [["inline:b"]])])
    text = extract_text("book.xlsx", data)

    assert text.index("第一页") < text.index("第二页")


def test_xlsx_missing_workbook_is_rejected():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", b"<Types/>")
    with pytest.raises(AppError) as excinfo:
        extract_text("broken.xlsx", buffer.getvalue())
    assert excinfo.value.status_code == 422


def test_xlsx_formula_uses_the_cached_value():
    """公式不自己算，但 Excel 存盘时会带上缓存值——那个值要能读出来。"""
    data = _xlsx(
        [("表", [["inline:数量", "inline:单价", 'raw:<c r="C1"><f>A1*B1</f><v>35</v></c>']])],
    )
    text = extract_text("sheet.xlsx", data)
    assert "35" in text


def test_legacy_office_formats_are_rejected_with_a_hint():
    with pytest.raises(AppError) as excinfo:
        extract_text("old.doc", b"binary")
    assert excinfo.value.status_code == 415
    assert ".docx" in excinfo.value.message


# ---------------------------------------------------------------------------
# 真实文件：装了 python-docx / openpyxl 才跑
# ---------------------------------------------------------------------------


def test_parses_a_real_python_docx_file():
    """用 python-docx 生成的真实文档——手写 OOXML 未必覆盖它的写法。"""
    docx = pytest.importorskip("docx")
    document = docx.Document()
    document.add_heading("季度报告", level=1)
    document.add_paragraph("第一段正文。")
    table = document.add_table(rows=2, cols=2)
    table.rows[0].cells[0].text = "指标"
    table.rows[0].cells[1].text = "数值"
    table.rows[1].cells[0].text = "营收"
    table.rows[1].cells[1].text = "1234"
    buffer = io.BytesIO()
    document.save(buffer)

    text = extract_text("real.docx", buffer.getvalue())
    assert "季度报告" in text
    assert "第一段正文。" in text
    assert "指标\t数值" in text
    assert "营收\t1234" in text


def test_parses_a_real_openpyxl_file():
    openpyxl = pytest.importorskip("openpyxl")
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "数据"
    sheet.append(["名称", "数量"])
    sheet.append(["螺丝", 42])
    buffer = io.BytesIO()
    workbook.save(buffer)

    text = extract_text("real.xlsx", buffer.getvalue())
    assert "数据" in text
    assert "名称\t数量" in text
    assert "螺丝\t42" in text


def test_parses_a_real_python_pptx_file():
    pptx = pytest.importorskip("pptx")
    presentation = pptx.Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[5])
    slide.shapes.title.text = "季度汇报"
    textbox = slide.shapes.add_textbox(0, 0, 1_000_000, 1_000_000)
    textbox.text = "华东区域增长 20%"
    table = slide.shapes.add_table(2, 2, 0, 1_000_000, 2_000_000, 1_000_000).table
    table.cell(0, 0).text = "指标"
    table.cell(0, 1).text = "数值"
    table.cell(1, 0).text = "营收"
    table.cell(1, 1).text = "1234"
    buffer = io.BytesIO()
    presentation.save(buffer)

    text = extract_text("report.pptx", buffer.getvalue())
    assert "# Slide 1" in text
    assert "季度汇报" in text
    assert "华东区域增长 20%" in text
    assert "指标\t数值" in text
    assert "营收\t1234" in text


def test_legacy_ppt_text_records_are_extracted():
    unicode_text = "旧版季度汇报".encode("utf-16-le")
    byte_text = "Legacy slide body".encode("cp1252")
    unicode_record = struct.pack("<HHI", 0, 4000, len(unicode_text)) + unicode_text
    byte_record = struct.pack("<HHI", 0, 4008, len(byte_text)) + byte_text
    container_payload = unicode_record + byte_record
    container = struct.pack("<HHI", 0xF, 1000, len(container_payload)) + container_payload

    assert _ppt_record_text(container) == ["旧版季度汇报", "Legacy slide body"]


def test_parses_a_real_legacy_ppt_file(tmp_path: Path):
    """LibreOffice 可用时，用真实 97-2003 文件守住 OLE 解析链路。"""
    office = shutil.which("soffice") or shutil.which("libreoffice")
    if office is None:
        pytest.skip("LibreOffice is required to generate the legacy .ppt fixture")
    pptx = pytest.importorskip("pptx")
    presentation = pptx.Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[5])
    slide.shapes.title.text = "旧版项目汇报"
    slide.shapes.add_textbox(0, 0, 2_000_000, 1_000_000).text = "里程碑已经完成"
    source = tmp_path / "legacy-source.pptx"
    presentation.save(source)
    subprocess.run(
        [
            office,
            f"-env:UserInstallation={(tmp_path / 'profile').as_uri()}",
            "--headless",
            "--convert-to",
            "ppt",
            "--outdir",
            str(tmp_path),
            str(source),
        ],
        check=True,
        capture_output=True,
        timeout=60,
    )
    converted = tmp_path / "legacy-source.ppt"

    text = extract_text(converted.name, converted.read_bytes())
    assert "旧版项目汇报" in text
    assert "里程碑已经完成" in text

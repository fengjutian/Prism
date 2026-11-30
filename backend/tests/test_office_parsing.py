"""Office 文档解析：docx / xlsx（只用标准库，不引 python-docx / openpyxl）。

夹具用 `zipfile` 现生成最小 OOXML，不留二进制文件——这样"文件长什么样"
在测试里是看得见的，而不是一个改不动也读不懂的 blob。
"""

from __future__ import annotations

import io
import zipfile

import pytest

from app.core.errors import AppError
from app.services.parsing import extract_text

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
S_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG_NS = "http://schemas.openxmlformats.org/package/2006/relationships"


def _docx(paragraphs: list[str], table: list[list[str]] | None = None) -> bytes:
    """生成最小 docx：段落 + 可选的一张表。"""
    parts = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        f'<w:document xmlns:w="{W_NS}"><w:body>',
    ]
    for text in paragraphs:
        parts.append(f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>")
    if table:
        parts.append("<w:tbl>")
        for row in table:
            parts.append("<w:tr>")
            for cell in row:
                parts.append(f"<w:tc><w:p><w:r><w:t>{cell}</w:t></w:r></w:p></w:tc>")
            parts.append("</w:tr>")
        parts.append("</w:tbl>")
    parts.append("</w:body></w:document>")
    xml = "".join(parts).encode("utf-8")

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", b"<Types/>")
        archive.writestr("word/document.xml", xml)
    return buffer.getvalue()


def _xlsx(
    sheets: list[tuple[str, list[list[tuple[str, str]]]]],
    shared: list[str],
) -> bytes:
    """生成最小 xlsx。

    sheets: [(工作表名, [[(单元格引用, 值), ...], ...])]
    值以 `s:<索引>` 表示共享字符串，`inline:<文本>` 表示内联字符串，其余按数字处理。
    """
    workbook_sheets: list[str] = []
    relationships: list[str] = []
    sheet_files: dict[str, bytes] = {}

    for index, (name, rows) in enumerate(sheets, start=1):
        rid = f"rId{index}"
        workbook_sheets.append(f'<sheet name="{name}" sheetId="{index}" r:id="{rid}"/>')
        relationships.append(f'<Relationship Id="{rid}" Target="worksheets/sheet{index}.xml"/>')

        cell_rows: list[str] = []
        for row_index, row in enumerate(rows, start=1):
            cells: list[str] = []
            for reference, value in row:
                if value.startswith("s:"):
                    cells.append(f'<c r="{reference}" t="s"><v>{value[2:]}</v></c>')
                elif value.startswith("inline:"):
                    cells.append(
                        f'<c r="{reference}" t="inlineStr"><is><t>{value[6:]}</t></is></c>'
                    )
                elif value.startswith("raw:"):
                    cells.append(value[4:])
                else:
                    cells.append(f'<c r="{reference}"><v>{value}</v></c>')
            cell_rows.append(f'<row r="{row_index}">{"".join(cells)}</row>')

        sheet_files[f"xl/worksheets/sheet{index}.xml"] = (
            f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<worksheet xmlns="{S_NS}"><sheetData>{"".join(cell_rows)}</sheetData></worksheet>'
        ).encode()

    shared_xml = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<sst xmlns="{S_NS}" count="{len(shared)}">'
        + "".join(f"<si><t>{text}</t></si>" for text in shared)
        + "</sst>"
    ).encode("utf-8")
    workbook_xml = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<workbook xmlns="{S_NS}" xmlns:r="{R_NS}">'
        f'<sheets>{"".join(workbook_sheets)}</sheets></workbook>'
    ).encode()
    rels_xml = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<Relationships xmlns="{PKG_NS}">{"".join(relationships)}</Relationships>'
    ).encode()

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", b"<Types/>")
        archive.writestr("xl/workbook.xml", workbook_xml)
        archive.writestr("xl/_rels/workbook.xml.rels", rels_xml)
        archive.writestr("xl/sharedStrings.xml", shared_xml)
        for path, data in sheet_files.items():
            archive.writestr(path, data)
    return buffer.getvalue()


# ---------------------------------------------------------------------------
# docx
# ---------------------------------------------------------------------------


def test_docx_paragraphs_are_extracted():
    data = _docx(["第一段标题", "第二段正文"])
    text = extract_text("report.docx", data)

    assert "第一段标题" in text
    assert "第二段正文" in text
    assert text.index("第一段标题") < text.index("第二段正文")


def test_docx_table_rows_are_tab_separated():
    data = _docx(["表前"], [["列一", "列二"], ["甲", "乙"]])
    text = extract_text("report.docx", data)

    assert "列一\t列二" in text
    assert "甲\t乙" in text


def test_docx_empty_paragraphs_are_skipped():
    data = _docx(["有内容", "", "   "])
    text = extract_text("report.docx", data)

    assert "有内容" in text
    assert text.strip() == "有内容"


def test_docx_that_is_not_a_zip_is_rejected():
    with pytest.raises(AppError) as excinfo:
        extract_text("broken.docx", b"not a zip at all")
    assert excinfo.value.status_code == 422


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
        [("数据", [[("A1", "s:0"), ("B1", "s:1")], [("A2", "inline:螺丝"), ("B2", "42")]])],
        ["名称", "数量"],
    )
    text = extract_text("sheet.xlsx", data)

    assert "## 数据" in text
    assert "名称\t数量" in text
    assert "螺丝\t42" in text


def test_xlsx_sheet_order_is_preserved():
    data = _xlsx(
        [("第一页", [[("A1", "inline:a")]]), ("第二页", [[("A1", "inline:b")]])],
        [],
    )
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

    formula_cell = 'raw:<c r="C1"><f>A1*B1</f><v>35</v></c>'
    data = _xlsx(
        [
            (
                "表",
                [
                    [("A1", "inline=数量"), ("B1", "inline=单价"), ("C1", formula_cell)],
                ],
            )
        ],
        [],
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
    sheet.title = "销售表"
    sheet.append(["名称", "数量", "单价"])
    sheet.append(["螺丝", 10, 3.5])
    second = workbook.create_sheet("说明")
    second.append(["第二页"])
    buffer = io.BytesIO()
    workbook.save(buffer)

    text = extract_text("real.xlsx", buffer.getvalue())

    assert "## 销售表" in text
    assert "名称\t数量\t单价" in text
    assert "螺丝\t10\t3.5" in text
    assert "## 说明" in text
    assert "第二页" in text

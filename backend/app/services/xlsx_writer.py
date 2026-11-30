"""最小 xlsx 写入器：只用标准库把二维表写成 .xlsx。

为什么自己写：仓库里已经有"用标准库读 xlsx"的能力（`services/parsing.py`），
但没有写的。引 openpyxl 意味着多一个依赖点——这个仓库的定位是不依赖外部
基础设施，而且导入依赖的代价是真实的（`python-multipart` 缺失曾让整个应用
启动失败）。

只做报表需要的那部分：
- 多个工作表，表名是中文也没问题（xlsx 内部是 UTF-8）；
- 字符串用**内联字符串**（`t="inlineStr"`），不建共享字符串表——少一张表、
  少一处索引要对；
- 数字写成数字单元格，Excel 里能直接求和；
- 表头加粗（一个最小的 styles.xml）；
- 不做样式、公式、合并单元格、图表、冻结窗格。

写出来的文件用本仓库的解析器能读回来（`tests/test_xlsx_writer.py` 有
round-trip 用例），装了 openpyxl 的环境还会用 openpyxl 再验一遍。
"""

from __future__ import annotations

import io
import re
import zipfile
from dataclasses import dataclass, field
from typing import Any

# XML 1.0 不允许的控制字符：留着会让 Excel 报"文件已损坏"
_INVALID_XML_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")

# Excel 的工作表名限制：不超过 31 字符，且不能含 []:*?/\
_ILLEGAL_SHEET_CHARS = re.compile(r"[\[\]:*?/\\]")

_XML_DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'


@dataclass
class Sheet:
    """一张工作表。`rows` 的第一行通常是表头。"""

    name: str
    rows: list[list[Any]] = field(default_factory=list)
    # 表头行数（默认 1）。表头用加粗样式。
    header_rows: int = 1


def _escape(text: str) -> str:
    text = _INVALID_XML_CHARS.sub("", text)
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def column_name(index: int) -> str:
    """0 → A，25 → Z，26 → AA。"""
    name = ""
    index += 1
    while index > 0:
        index, remainder = divmod(index - 1, 26)
        name = chr(65 + remainder) + name
    return name


def sanitize_sheet_name(name: str, taken: set[str] | None = None) -> str:
    """把工作表名收拾成 Excel 接受的样子。"""
    cleaned = _ILLEGAL_SHEET_CHARS.sub("_", name).strip() or "Sheet"
    cleaned = cleaned[:31]
    if taken is None:
        return cleaned
    # 名字不能重复：重名的表 Excel 打开时会报错
    candidate = cleaned
    suffix = 2
    while candidate in taken:
        tail = f"~{suffix}"
        candidate = cleaned[: 31 - len(tail)] + tail
        suffix += 1
    taken.add(candidate)
    return candidate


def _cell_xml(reference: str, value: Any, style: int | None) -> str:
    """一个单元格。"""
    style_attr = f' s="{style}"' if style else ""
    if value is None:
        return f'<c r="{reference}"{style_attr}/>'
    if isinstance(value, bool):
        # 布尔在 xlsx 里是 0/1，没有独立类型
        return f'<c r="{reference}"{style_attr}><v>{1 if value else 0}</v></c>'
    if isinstance(value, int):
        return f'<c r="{reference}"{style_attr}><v>{value}</v></c>'
    if isinstance(value, float):
        return f'<c r="{reference}"{style_attr}><v>{value!r}</v></c>'
    text = _escape(str(value))
    # 前后空格靠 xml:space="preserve" 保住
    space = ' xml:space="preserve"' if text != text.strip() else ""
    return (
        f'<c r="{reference}"{style_attr} t="inlineStr">'
        f"<is><t{space}>{text}</t></is></c>"
    )


def _sheet_xml(sheet: Sheet) -> str:
    parts = [
        _XML_DECL,
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">',
        "<sheetData>",
    ]
    for row_index, row in enumerate(sheet.rows):
        style = 1 if row_index < sheet.header_rows else None
        cells = []
        for column_index, value in enumerate(row):
            reference = f"{column_name(column_index)}{row_index + 1}"
            cells.append(_cell_xml(reference, value, style))
        parts.append(f'<row r="{row_index + 1}">{"".join(cells)}</row>')
    parts.append("</sheetData></worksheet>")
    return "".join(parts)


_STYLES_XML = (
    _XML_DECL
    + '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
    '<fonts count="2">'
    '<font><sz val="11"/><name val="Calibri"/></font>'
    '<font><b/><sz val="11"/><name val="Calibri"/></font>'
    "</fonts>"
    '<fills count="2">'
    '<fill><patternFill patternType="none"/></fill>'
    '<fill><patternFill patternType="gray125"/></fill>'
    "</fills>"
    '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
    '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
    '<cellXfs count="2">'
    '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
    '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/>'
    "</cellXfs>"
    '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
    "</styleSheet>"
)


def write_xlsx(sheets: list[Sheet]) -> bytes:
    """把若干工作表写成一个 .xlsx 文件的字节。"""
    if not sheets:
        raise ValueError("至少要有一张工作表")

    names: set[str] = set()
    prepared: list[Sheet] = []
    for sheet in sheets:
        sheet.name = sanitize_sheet_name(sheet.name, names)
        prepared.append(sheet)

    content_types = [
        _XML_DECL,
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">',
        '<Default Extension="rels" '
        'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
        '<Default Extension="xml" ContentType="application/xml"/>',
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.'
        'openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>',
        '<Override PartName="/xl/styles.xml" ContentType="application/vnd.'
        'openxmlformats-officedocument.spreadsheetml.styles+xml"/>',
    ]
    for index in range(1, len(prepared) + 1):
        content_types.append(
            f'<Override PartName="/xl/worksheets/sheet{index}.xml" ContentType="application/vnd.'
            'openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        )
    content_types.append("</Types>")

    workbook = [
        _XML_DECL,
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">',
        "<sheets>",
    ]
    workbook_rels = [
        _XML_DECL,
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">',
    ]
    for index, sheet in enumerate(prepared, start=1):
        workbook.append(
            f'<sheet name="{_escape(sheet.name)}" sheetId="{index}" r:id="rId{index}"/>'
        )
        workbook_rels.append(
            f'<Relationship Id="rId{index}" Type="http://schemas.openxmlformats.org/'
            f'officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{index}.xml"/>'
        )
    workbook.append("</sheets></workbook>")
    workbook_rels.append(
        f'<Relationship Id="rId{len(prepared) + 1}" Type="http://schemas.openxmlformats.org/'
        'officeDocument/2006/relationships/styles" Target="styles.xml"/>'
    )
    workbook_rels.append("</Relationships>")

    root_rels = (
        _XML_DECL
        + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
        'relationships/officeDocument" Target="xl/workbook.xml"/>'
        "</Relationships>"
    )

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", "".join(content_types))
        archive.writestr("_rels/.rels", root_rels)
        archive.writestr("xl/workbook.xml", "".join(workbook))
        archive.writestr("xl/_rels/workbook.xml.rels", "".join(workbook_rels))
        archive.writestr("xl/styles.xml", _STYLES_XML)
        for index, sheet in enumerate(prepared, start=1):
            archive.writestr(f"xl/worksheets/sheet{index}.xml", _sheet_xml(sheet))
    return buffer.getvalue()

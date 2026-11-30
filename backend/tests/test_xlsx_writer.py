"""xlsx 写入器：结构正确 + 能被读回来。

两个验证方向：
1. **round-trip**：用本仓库的解析器读回来，内容要对得上；
2. **openpyxl**（装了才跑）：用第三方实现独立验一遍——自己写的写自己读，
   两边用同一个假设，只能证明"自洽"，证明不了"Excel 能打开"。
"""

from __future__ import annotations

import io
import re
import zipfile

import pytest

from app.services.parsing import extract_text
from app.services.xlsx_writer import (
    Sheet,
    column_name,
    sanitize_sheet_name,
    write_xlsx,
)


def _sheets(data: bytes) -> list[str]:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return sorted(archive.namelist())


def _row_xml(sheet_xml: str, row: int) -> str:
    """取出某一整行 <row r="N">...</row> 的原始 XML。"""
    match = re.search(rf'<row r="{row}"[^>]*>.*?</row>', sheet_xml, re.S)
    assert match, f"没找到第 {row} 行"
    return match.group(0)


def test_column_name_sequence():
    assert column_name(0) == "A"
    assert column_name(25) == "Z"
    assert column_name(26) == "AA"
    assert column_name(27) == "AB"


def test_sheet_name_is_sanitized():
    assert sanitize_sheet_name("a/b:c") == "a_b_c"
    assert sanitize_sheet_name("   ") == "Sheet"
    assert len(sanitize_sheet_name("x" * 50)) == 31


def test_duplicate_sheet_names_are_made_unique():
    taken: set[str] = set()
    first = sanitize_sheet_name("概览", taken)
    second = sanitize_sheet_name("概览", taken)
    assert first == "概览"
    assert second != first


def test_written_file_has_required_parts():
    data = write_xlsx([Sheet("概览", [["列", "值"], ["a", 1]])])
    names = _sheets(data)
    for required in [
        "[Content_Types].xml",
        "_rels/.rels",
        "xl/workbook.xml",
        "xl/_rels/workbook.xml.rels",
        "xl/styles.xml",
        "xl/worksheets/sheet1.xml",
    ]:
        assert required in names


def test_round_trip_through_own_parser():
    rows = [
        ["日期", "运行数", "失败数"],
        ["2026-11-01", 12, 0],
        ["2026-11-02", 8, 2],
    ]
    data = write_xlsx([Sheet("时间序列", rows)])

    text = extract_text("usage.xlsx", data)
    assert "## 时间序列" in text
    assert "日期" in text and "运行数" in text and "失败数" in text
    assert "2026-11-01" in text
    assert "12" in text and "8" in text


def test_special_characters_are_escaped():
    rows = [["a<b&c", 'd"e', "中文"]]
    data = write_xlsx([Sheet("转义", rows)])
    text = extract_text("usage.xlsx", data)
    assert "a<b&c" in text
    assert 'd"e' in text
    assert "中文" in text


def test_control_characters_are_stripped():
    """XML 1.0 不允许控制字符：留着会让 Excel 报"文件已损坏"。"""
    data = write_xlsx([Sheet("控制字符", [["ok\x00\x07bad"]])])
    text = extract_text("usage.xlsx", data)
    assert "ok" in text and "bad" in text


def test_multiple_sheets():
    data = write_xlsx(
        [
            Sheet("一", [["x"]]),
            Sheet("二", [["y"]]),
        ]
    )
    names = _sheets(data)
    assert "xl/worksheets/sheet1.xml" in names
    assert "xl/worksheets/sheet2.xml" in names

    text = extract_text("usage.xlsx", data)
    assert "## 一" in text
    assert "## 二" in text


def test_empty_workbook_is_rejected():
    with pytest.raises(ValueError):
        write_xlsx([])


def test_numbers_are_written_as_numbers():
    """数字要能直接在 Excel 里求和，不能全写成文本。"""
    data = write_xlsx([Sheet("数字", [["n"], [42], [3.5]])])
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        sheet = archive.read("xl/worksheets/sheet1.xml").decode("utf-8")
    assert '<c r="A2"><v>42</v></c>' in sheet
    assert '<c r="A3"><v>3.5</v></c>' in sheet
    # 数字行不带 t="inlineStr"（表头是字符串，带它是正常的）
    assert 't="inlineStr"' not in _row_xml(sheet, 2)
    assert 't="inlineStr"' not in _row_xml(sheet, 3)
    assert 't="inlineStr"' in _row_xml(sheet, 1)


# ---------------------------------------------------------------------------
# 第三方实现独立验证
# ---------------------------------------------------------------------------


def test_openpyxl_can_open_the_file():
    openpyxl = pytest.importorskip("openpyxl")

    rows = [["日期", "运行数"], ["2026-11-01", 12]]
    data = write_xlsx([Sheet("概览", rows)])

    workbook = openpyxl.load_workbook(io.BytesIO(data))
    sheet = workbook["概览"]
    assert sheet.cell(row=1, column=1).value == "日期"
    assert sheet.cell(row=2, column=1).value == "2026-11-01"
    assert sheet.cell(row=2, column=2).value == 12
    # 表头是加粗的
    assert sheet.cell(row=1, column=1).font.bold is True
    assert sheet.cell(row=2, column=1).font.bold is not True

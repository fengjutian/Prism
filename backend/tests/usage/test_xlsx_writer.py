"""用量 XLSX 导出的工作簿内容。

导出用 openpyxl 生成（`usage_reporting/usage_xlsx.py`），这里盯住的是
「导出的表和屏幕上的数是不是同一份」——列名、行的顺序、数字的类型。
"""

from __future__ import annotations

from io import BytesIO

from openpyxl import load_workbook

from app.services.usage_reporting.usage import UsageBucket
from app.services.usage_reporting.usage_xlsx import build_usage_xlsx


def _rows(payload: bytes) -> tuple[list[str], list[tuple]]:
    workbook = load_workbook(BytesIO(payload))
    sheet = workbook.worksheets[0]
    rows = list(sheet.iter_rows(values_only=True))
    workbook.close()
    return [str(cell) for cell in rows[0]], rows[1:]


def _bucket(key: str, **kwargs) -> UsageBucket:
    return UsageBucket(key=key, **kwargs)


def test_workbook_has_one_titled_sheet():
    payload = build_usage_xlsx([_bucket("2026-01-01")])

    workbook = load_workbook(BytesIO(payload))
    assert len(workbook.worksheets) == 1
    assert workbook.worksheets[0].title == "用量趋势"
    workbook.close()


def test_header_row_lists_the_exported_columns():
    header, _ = _rows(build_usage_xlsx([_bucket("2026-01-01")]))

    assert header[0] == "时间桶（UTC）"
    assert "运行次数" in header
    assert "工具调用" in header
    assert "平均耗时（ms）" in header


def test_each_bucket_becomes_one_row_in_order():
    payload = build_usage_xlsx(
        [_bucket("2026-01-01", runs=3), _bucket("2026-01-02", runs=5)]
    )

    _, rows = _rows(payload)
    assert [row[0] for row in rows] == ["2026-01-01", "2026-01-02"]
    assert [row[1] for row in rows] == [3, 5]


def test_numbers_are_written_as_numbers():
    """数字必须是数字型——写成文本就没法在 Excel 里求和了。"""
    payload = build_usage_xlsx(
        [_bucket("2026-01-01", runs=4, tool_calls=9, errors=2, duration_total_ms=100, duration_count=4)]
    )

    _, rows = _rows(payload)
    row = rows[0]
    assert isinstance(row[1], int)
    assert isinstance(row[5], int)
    # 平均耗时是派生列：100/4 = 25
    assert row[9] == 25


def test_bucket_key_stays_text():
    """时间桶是 ISO 日期字符串，不能被 Excel 当成序列号。"""
    payload = build_usage_xlsx([_bucket("2026-01-01", runs=1)])

    workbook = load_workbook(BytesIO(payload))
    sheet = workbook.worksheets[0]
    assert sheet["A2"].data_type == "s"
    assert sheet["A2"].value == "2026-01-01"
    workbook.close()


def test_empty_input_still_produces_a_readable_workbook():
    """空窗口也要能导出——表头在，行数为 0。"""
    header, rows = _rows(build_usage_xlsx([]))

    assert header[0] == "时间桶（UTC）"
    assert rows == []


def test_sheet_freezes_the_header_row():
    payload = build_usage_xlsx([_bucket("2026-01-01")])

    workbook = load_workbook(BytesIO(payload))
    assert workbook.worksheets[0].freeze_panes == "A2"
    workbook.close()

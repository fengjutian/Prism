"""Workbook formatting adapted from Octop 3935f843.

Copyright (c) 2026 Octop. See docs/features/usage-xlsx-export.md for the MIT license.
"""

from collections.abc import Sequence
from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from app.services.usage_reporting.usage import UsageBucket

XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

_COLUMNS = (
    ("时间桶（UTC）", "key"),
    ("运行次数", "runs"),
    ("成功", "succeeded"),
    ("失败", "failed"),
    ("运行中", "running"),
    ("工具调用", "tool_calls"),
    ("输入字符数", "prompt_chars"),
    ("输出字符数", "answer_chars"),
    ("错误数", "errors"),
    ("平均耗时（ms）", "avg_duration_ms"),
)


def build_usage_xlsx(items: Sequence[UsageBucket]) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "用量趋势"
    sheet.append([label for label, _ in _COLUMNS])
    for item in items:
        sheet.append([getattr(item, field) for _, field in _COLUMNS])
        sheet.cell(sheet.max_row, 1).data_type = "s"

    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="24466B")
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    sheet.row_dimensions[1].height = 22
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions

    for col in range(1, len(_COLUMNS) + 1):
        cells = sheet.iter_rows(min_col=col, max_col=col, max_row=min(sheet.max_row, 200))
        width = max(len(str(cell.value)) for (cell,) in cells)
        sheet.column_dimensions[get_column_letter(col)].width = max(16, min(36, width + 2))

    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()

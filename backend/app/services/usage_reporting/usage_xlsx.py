"""Workbook formatting adapted from Octop 3935f843.

Copyright (c) 2026 Octop. See docs/features/operations/usage-xlsx-export.md for the MIT license.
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
    ("输入 token", "prompt_tokens"),
    ("输出 token", "completion_tokens"),
)


def build_usage_xlsx(items: Sequence[UsageBucket], *, currency: str = "USD") -> bytes:
    """导出时间序列。

    金额列单独放在最后，并且**同时导出覆盖率**：只给一个金额，
    运维会把它当成「本窗口的真实花费」；覆盖率不足 100% 时它就只是下限。
    """
    columns = (
        *_COLUMNS,
        (f"金额（{currency}）", "cost_amount"),
        ("计费覆盖率", "cost_coverage"),
    )

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "用量趋势"
    sheet.append([label for label, _ in columns])
    for item in items:
        sheet.append([getattr(item, field) for _, field in columns])
        sheet.cell(sheet.max_row, 1).data_type = "s"

    # 金额按两位小数显示，避免 Excel 里出现 0.30000000000000004
    cost_column = len(columns)
    for row in sheet.iter_rows(
        min_row=2, min_col=cost_column, max_col=cost_column, max_row=sheet.max_row
    ):
        for cell in row:
            cell.number_format = "0.000000"

    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="24466B")
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    sheet.row_dimensions[1].height = 22
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions

    for col in range(1, len(columns) + 1):
        cells = sheet.iter_rows(min_col=col, max_col=col, max_row=min(sheet.max_row, 200))
        width = max(len(str(cell.value)) for (cell,) in cells)
        sheet.column_dimensions[get_column_letter(col)].width = max(16, min(36, width + 2))

    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()

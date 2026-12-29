from collections import defaultdict
from itertools import zip_longest

from openpyxl import Workbook, load_workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import PatternFill
from openpyxl.utils import get_column_letter

from prism_tools.engines.local import local_office, local_zip


def append(ws, row):
    ws.append(row)
    index = ws._current_row
    for i, v in enumerate(row, 1):
        if isinstance(v, str):
            ws.cell(index, i).data_type = "s"


def _write(rows):
    book = Workbook()
    ws = book.active
    for row in rows:
        append(ws, row)
    return book


def _rows(ws):
    if ws.max_row * ws.max_column > 100000 or ws.max_column > 1024:
        raise ValueError
    return list(ws.values)


def _plain(ws):
    if any(c.data_type == "f" for row in ws for c in row):
        raise ValueError


def _number(v):
    return isinstance(v, int | float) and not isinstance(v, bool)


def excel(op, a, data):
    book = load_workbook(local_office._source(data[0]), keep_links=False)
    ws = book[a["sheet"]]
    rows = _rows(ws)
    header, *body = rows
    col = a.get("column", 1) - 1
    if col >= len(header):
        raise ValueError
    if op == "compare":
        other = _rows(load_workbook(local_office._source(data[1]), keep_links=False)[a["sheet"]])
        changed = [i for i, (x, y) in enumerate(zip_longest(rows, other), 1) if x != y]
        return {"changed_rows": changed[:500], "total": len(changed)}
    if op == "lookup":
        matches = [r for r in body if str(r[col]) == a["old"]]
        return {"total": len(matches), "rows": [[str(v)[:128] for v in row[:32]] for row in matches[:25]]}
    if op == "profile":
        result = []
        for name, values in zip(header, zip(*body, strict=True), strict=False):
            numbers = [n for n in values if _number(n)]
            result.append(
                {
                    "column": str(name)[:80],
                    "empty": values.count(None),
                    "minimum": min(numbers, default=None),
                    "maximum": max(numbers, default=None),
                }
            )
        return {"columns": result}
    if op == "conditional_format":
        letter = get_column_letter(col + 1)
        ws.conditional_formatting.add(
            f"{letter}2:{letter}{max(2, ws.max_row)}",
            CellIsRule(
                operator="greaterThan", formula=[str(a["cutoff"])], fill=PatternFill("solid", fgColor="FFE799")
            ),
        )
    elif op == "print":
        ws.page_setup.orientation = "landscape"
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 0
        ws.sheet_properties.pageSetUpPr.fitToPage = True
    elif op == "hide":
        ws.column_dimensions[get_column_letter(col + 1)].hidden = True
    elif op == "protect":
        ws.protection.sheet = True
    else:
        _plain(ws)
        groups = defaultdict(list)
        for row in body:
            groups[row[col]].append(row)
        output = [header]
        if op == "split":
            if not 1 <= len(groups) <= 50:
                raise ValueError
            files = {}
            for i, part in enumerate(groups.values(), 1):
                files[f"group-{i}.xlsx"] = local_office._save(_write([header, *part]), "xlsx")[1]
            return "zip", local_zip._pack(files)[0][1]
        if op == "clean":
            output = [
                [v.strip() if isinstance(v, str) else v for v in row]
                for row in rows
                if any(v is not None and str(v).strip() for v in row)
            ]
        elif op == "deduplicate":
            output.extend(group[0] for group in groups.values())
        elif op == "transpose":
            if len(rows) > 16384:
                raise ValueError
            output = list(zip(*rows, strict=True))
        elif op == "sort":
            output.extend(
                sorted(
                    body,
                    key=lambda r: (
                        r[col] is None,
                        not _number(r[col]),
                        r[col] if _number(r[col]) else str(r[col]),
                    ),
                )
            )
        elif op == "join":
            second = book[a["other"]]
            keys, *right = _rows(second)
            _plain(second)
            idx = keys.index(header[col])
            mapping = {r[idx]: r for r in right}
            if len(mapping) != len(right) or len(rows) * (len(keys) + len(header)) > 100000:
                raise ValueError
            output = [header + keys[:idx] + keys[idx + 1 :]]
            size = 0
            for row in body:
                matched = mapping.get(row[col], (None,) * len(keys))
                size += sum(len(v) for v in matched if isinstance(v, str))
                if size > 8000000:
                    raise ValueError
                output.append(row + matched[:idx] + matched[idx + 1 :])
        else:
            j = a["series"] - 1
            if not body or not all(_number(row[j]) for row in body):
                raise ValueError
            if op == "pivot":
                m = a["metric"] - 1
                columns = list(dict.fromkeys(row[m] for row in body))
                if len(columns) > 512 or len(columns) * len(groups) > 100000:
                    raise ValueError
                output = [[header[col], *columns]]
                for key, part in groups.items():
                    totals = defaultdict(float)
                    for row in part:
                        totals[row[m]] += row[j]
                    output.append([key, *[totals[c] for c in columns]])
            else:
                output = [[header[col], header[j]], *[[k, sum(r[j] for r in part)] for k, part in groups.items()]]
        book = _write(output)
        if op == "dashboard":
            ws = book.active
            chart = BarChart()
            chart.add_data(Reference(ws, min_col=2, min_row=1, max_row=len(output)), titles_from_data=True)
            chart.set_categories(Reference(ws, min_col=1, min_row=2, max_row=len(output)))
            ws.add_chart(chart, "D2")
    return local_office._save(book, "xlsx")

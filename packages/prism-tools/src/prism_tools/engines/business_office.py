"""Optional Office readers and in-memory XLSX artifact builders."""

import io
import re
from collections import Counter, defaultdict
from zipfile import ZIP_DEFLATED, ZipFile

import pymupdf
from docx import Document
from openpyxl import Workbook, load_workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.formula import Tokenizer
from openpyxl.styles import PatternFill

from .business_data import compare, keyed, money


def extract(body):
    if body.startswith(b"%PDF"):
        with pymupdf.open(stream=body, filetype="pdf") as pdf:
            if len(pdf) > 200 or pdf.needs_pass:
                raise ValueError("Expected up to 200 unencrypted pages")
            return "\n".join(page.get_text() for page in pdf)
    doc = Document(io.BytesIO(body))
    parts = [p.text for p in doc.paragraphs]
    for table in doc.tables:
        parts.extend("\t".join(c.text for c in row.cells) for row in table.rows)
    return "\n".join(parts)


def tables(body):
    if body.startswith(b"%PDF"):
        with pymupdf.open(stream=body, filetype="pdf") as pdf:
            if len(pdf) > 100 or pdf.needs_pass:
                raise ValueError("Expected up to 100 unencrypted pages")
            blocks = [(i, t.extract()) for i, page in enumerate(pdf, 1) for t in page.find_tables().tables]
    else:
        doc = Document(io.BytesIO(body))
        blocks = [(None, [[c.text for c in r.cells] for r in t.rows]) for t in doc.tables]
    result = []
    for page, rows in blocks:
        if not rows:
            continue
        if result and result[-1]["header"] == rows[0]:
            result[-1]["rows"].extend(rows[1:])
            if page:
                result[-1]["pages"].append(page)
        else:
            result.append({"header": rows[0], "rows": rows[1:], "pages": [page] if page else []})
    return result


def workbook(body):
    preview = load_workbook(io.BytesIO(body), read_only=True, keep_links=False)
    try:
        if sum((s.max_row or 1) * (s.max_column or 1) for s in preview) > 200000:
            raise ValueError("Workbook exceeds 200000 cells")
    finally:
        preview.close()
    return load_workbook(io.BytesIO(body), keep_links=False)


def save(book):
    stream = io.BytesIO()
    book.save(stream)
    return stream.getvalue()


def put(cell, value):
    cell.value = value
    if isinstance(value, str):
        cell.data_type = "s"


def records(sheet):
    it = sheet.values
    names = next(it, ())
    if not names or not all(isinstance(k, str) and k.strip() for k in names) or len(set(names)) != len(names):
        raise ValueError("Expected distinct nonempty column headers")
    return [dict(zip(names, row, strict=True)) for row in it]


def build(rows):
    book = Workbook()
    sheet = book.active
    for i, row in enumerate([list(rows[0]), *(list(r.values()) for r in rows)], 1):
        for j, value in enumerate(row, 1):
            put(sheet.cell(i, j), value)
    return book


def inspect(book, op):
    issues = []
    for sheet in book:
        formats = defaultdict(Counter)
        for row in sheet:
            for c in row:
                base = {"sheet": sheet.title, "cell": c.coordinate}
                if op == "quality_check":
                    if c.value is None or c.data_type == "e" or (c.data_type == "f" and "#REF!" in str(c.value)):
                        issues.append({**base, "issue": "blank" if c.value is None else "error"})
                    elif c.row > 1:
                        formats[c.column][c.number_format] += 1
                elif c.data_type == "f":
                    parts = Tokenizer(c.value).items
                    if op == "formula_trace":
                        detail = {"references": [t.value for t in parts if t.subtype == "RANGE"]}
                    else:
                        detail = {
                            "tokens": [{"type": t.type, "subtype": t.subtype, "value": t.value} for t in parts]
                        }
                    issues.append({**base, "formula": c.value, **detail})
        if op == "quality_check":
            for row in sheet.iter_rows(min_row=2):
                for c in row:
                    if (
                        c.value is not None
                        and len(formats[c.column]) > 1
                        and c.number_format != formats[c.column].most_common(1)[0][0]
                    ):
                        issues.append({"sheet": sheet.title, "cell": c.coordinate, "issue": "format"})
    return issues


def diff(left, right):
    def snapshot(book):
        return {
            (s.title, c.coordinate): str(c.value) if c.data_type == "d" else c.value
            for s in book
            for row in s
            for c in row
            if c.value is not None
        }

    old, new = snapshot(left), snapshot(right)
    return {
        "added_sheets": sorted(set(right.sheetnames) - set(left.sheetnames)),
        "removed_sheets": sorted(set(left.sheetnames) - set(right.sheetnames)),
        "changes": [
            {"sheet": s, "cell": c, "before": old.get((s, c)), "after": new.get((s, c))}
            for s, c in sorted(old.keys() | new.keys())
            if old.get((s, c)) != new.get((s, c))
        ],
    }


def batch(op, a, body, rows):
    stream = io.BytesIO()
    with ZipFile(stream, "w", ZIP_DEFLATED) as z:
        if op == "split_by_column":
            groups = defaultdict(list)
            for row in rows:
                groups[row[a["column"]]].append(row)
            if len(groups) > 100:
                raise ValueError("Too many groups")
            for i, group in enumerate(groups.values(), 1):
                z.writestr(f"group-{i}.xlsx", save(build(group)))
        else:
            items = a["records"]
            if not isinstance(items, list) or not 1 <= len(items) <= 50:
                raise ValueError("Expected 1-50 template records")
            for i, item in enumerate(items, 1):
                book = workbook(body)
                for sheet in book:
                    for row in sheet:
                        for c in row:
                            if c.data_type == "s" and isinstance(c.value, str) and "{{" in c.value:
                                put(
                                    c,
                                    re.sub(r"\{\{([^{}]+)\}\}", lambda m, record=item: str(record[m[1]]), c.value),
                                )
                z.writestr(f"report-{i}.xlsx", save(book))
    return "zip", stream.getvalue()


def excel(op, a, bodies):
    book = workbook(bodies[0])
    if op == "compare_workbooks":
        return diff(book, workbook(bodies[1]))
    if op in {"formula_trace", "formula_explain", "quality_check"}:
        return inspect(book, op)
    if op == "template_fill":
        return batch(op, a, bodies[0], None)
    if op == "reconcile":
        names = a["sheets"]
        if not isinstance(names, list) or len(names) != 2 or len(set(names)) != 2:
            raise ValueError("Expected two distinct sheets")
        tabs = [records(book[s]) for s in names]
        report = compare(tabs, a)
        matched = set(report["matched"])
        changed = {r["key"] for r in report["changed"]}
        for s, rows in zip(names, tabs, strict=True):
            sheet = book[s]
            col = sheet.max_column + 1
            sheet.cell(1, col, "status")
            for i, k in enumerate(keyed(rows, a["key"]), 2):
                status = "matched" if k in matched else "changed" if k in changed else "unmatched"
                sheet.cell(i, col, status).fill = PatternFill(
                    "solid", fgColor="C6EFCE" if k in matched else "FFC7CE"
                )
        return "xlsx", save(book)
    sheet = book.active
    rows = records(sheet)
    if not rows:
        raise ValueError("Expected data rows")
    if op == "split_by_column":
        return batch(op, a, bodies[0], rows)
    if op == "consolidate":
        for b in bodies[1:]:
            extra = records(workbook(b).active)
            if not extra or list(extra[0]) != list(rows[0]):
                raise ValueError("Mismatched headers")
            rows.extend(extra)
        book = build(rows)
    elif op == "batch_update":
        key = a["key"]
        index = {k: i for i, k in enumerate(keyed(rows, key), 2)}
        columns = {k: j for j, k in enumerate(rows[0], 1)}
        for k, record in keyed(a["records"], key).items():
            for col, value in record.items():
                if col != key:
                    put(sheet.cell(index[k], columns[col]), value)
    elif op == "group_dashboard":
        sums = Counter()
        for row in rows:
            sums[row[a["column"]]] += money(row[a["amount"]])
        dash = book.create_sheet("Dashboard")
        dash.append(["Group", "Total"])
        for i, (k, total) in enumerate(sums.items(), 2):
            put(dash.cell(i, 1), k)
            dash.cell(i, 2, float(total))
        chart = BarChart()
        chart.add_data(Reference(dash, min_col=2, min_row=1, max_row=dash.max_row), titles_from_data=True)
        chart.set_categories(Reference(dash, min_col=1, min_row=2, max_row=dash.max_row))
        dash.add_chart(chart, "D2")
    return "xlsx", save(book)

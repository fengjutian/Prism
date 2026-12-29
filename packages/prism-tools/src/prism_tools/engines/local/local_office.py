"""Bounded OOXML readers and copy-on-write operations."""

from __future__ import annotations

import csv
import io
import math
import zipfile

from docx import Document
from openpyxl import Workbook, load_workbook
from pptx import Presentation


def _source(data: bytes) -> io.BytesIO:
    stream = io.BytesIO(data)
    with zipfile.ZipFile(stream) as z:
        entries = z.infolist()
        if len(entries) > 2000 or sum(e.file_size for e in entries) > 32 * 1024**2:
            raise ValueError
        for e in entries:
            if e.filename.lower().endswith("vbaproject.bin"):
                raise ValueError
            if e.filename.lower().endswith((".xml", ".rels")) and b"<!DOCTYPE" in z.read(e).replace(b"\0", b""):
                raise ValueError
    stream.seek(0)
    return stream


def _save(document, ext):
    output = io.BytesIO()
    document.save(output)
    return ext, output.getvalue()


def _replace(paragraphs, args):
    changed = False
    budget = 1_000_000
    for p in paragraphs:
        for run in p.runs:
            count = run.text.count(args["old"])
            if count:
                budget -= count * len(args["new"])
                if budget < 0:
                    raise ValueError
                run.text = run.text.replace(args["old"], args["new"])
                changed = True
    if not changed:
        raise ValueError


def word(op, a, data):
    doc = Document(_source(data)) if data is not None else Document()
    if op == "info":
        return {
            "paragraphs": len(doc.paragraphs),
            "tables": len(doc.tables),
            "sections": len(doc.sections),
            "images": len(doc.inline_shapes),
            "hyperlinks": sum(len(p.hyperlinks) for p in doc.paragraphs),
            "comments": len(doc.comments),
        }
    if op == "read":
        return {
            "paragraphs": [p.text[:2000] for p in doc.paragraphs[:100]],
            "truncated": len(doc.paragraphs) > 100,
        }
    if op == "tables":
        return {
            "tables": [
                [[c.text[:256] for c in row.cells[:20]] for row in table.rows[:40]] for table in doc.tables[:5]
            ]
        }
    if op in {"create", "append"}:
        if op == "create":
            doc.add_heading(a["title"], 0)
        for line in a["text"].splitlines():
            doc.add_paragraph(line)
    elif op == "replace":
        _replace(doc.paragraphs, a)
    elif op == "add_table":
        rows = a["rows"]
        table = doc.add_table(rows=len(rows), cols=max(map(len, rows)))
        for dest, src in zip(table.rows, rows, strict=True):
            for cell, value in zip(dest.cells, src, strict=False):
                cell.text = "" if value is None else str(value)
    else:
        raise ValueError
    return _save(doc, "docx")


def _csv_value(v):
    if isinstance(v, str) and (v.lstrip().startswith(("=", "+", "-", "@")) or v.startswith(("\t", "\r", "\n"))):
        return "'" + v
    return v


def excel(op, a, data):
    book = load_workbook(_source(data), keep_links=False) if data is not None else Workbook()
    if op == "sheets":
        return {
            "sheets": [
                {
                    "name": s.title,
                    "rows": s.max_row,
                    "columns": s.max_column,
                    "state": s.sheet_state,
                }
                for s in book.worksheets[:100]
            ]
        }
    if op == "create":
        ws = book.active
        ws.title = a["sheet"]
    elif op == "add_sheet":
        if a["sheet"].casefold() in {n.casefold() for n in book.sheetnames}:
            raise ValueError
        ws = book.create_sheet(a["sheet"])
    else:
        ws = book[a["sheet"]]
    row, col = a.get("row", 1), a.get("column", 1)
    if op == "read":
        return {
            "rows": [
                [str(v)[:512] if v is not None and not isinstance(v, int | float | bool) else v for v in line]
                for line in ws.iter_rows(
                    min_row=row,
                    max_row=row + a["height"] - 1,
                    min_col=col,
                    max_col=col + a["width"] - 1,
                    values_only=True,
                )
            ]
        }
    if op == "summary":
        if ws.max_row > 100000:
            raise ValueError
        nums = [
            v
            for (v,) in ws.iter_rows(min_col=col, max_col=col, values_only=True)
            if type(v) in (float, int) and math.isfinite(v)
        ]
        return {
            "count": len(nums),
            "sum": sum(nums),
            "min": min(nums, default=None),
            "max": max(nums, default=None),
            "mean": sum(nums) / len(nums) if nums else None,
        }
    if op == "csv":
        if ws.max_row * ws.max_column > 100000:
            raise ValueError
        output = io.StringIO()
        writer = csv.writer(output)
        for values in ws.values:
            writer.writerow(_csv_value(v) for v in values)
        return "csv", output.getvalue().encode("utf-8-sig")
    if op not in {"write", "create", "add_sheet"}:
        raise ValueError
    for i, line in enumerate(a["rows"], row):
        for j, value in enumerate(line, col):
            cell = ws.cell(i, j)
            cell.value = value
            if isinstance(value, str):
                cell.data_type = "s"
    return _save(book, "xlsx")


def ppt(op, a, data):
    deck = Presentation(_source(data)) if data is not None else Presentation()
    if op == "create":
        widths = {"16:9": 12192000, "4:3": 9144000, "16:10": 10972800}
        deck.slide_width = a.get("width_emu", widths[a.get("aspect_ratio", "16:9")])
        deck.slide_height = a.get("height_emu", 6858000)
    if op == "info":
        return {
            "slides": len(deck.slides),
            "width_emu": deck.slide_width,
            "height_emu": deck.slide_height,
            "layouts": len(deck.slide_layouts),
            "notes": sum(bool(slide.has_notes_slide) for slide in deck.slides),
            "hidden": sum(slide._element.get("show") in {"0", "false", "off"} for slide in deck.slides),
        }
    if op in {"read", "notes"}:
        slide = deck.slides[a["page"] - 1]
        if op == "notes":
            notes = slide.notes_slide.notes_text_frame if slide.has_notes_slide else None
            return {"notes": notes.text[:16000] if notes else ""}
        return {"text": "\n".join(s.text for s in slide.shapes if s.has_text_frame)[:16000]}
    if op == "replace":
        _replace(
            (
                p
                for slide in deck.slides
                for s in slide.shapes
                if s.has_text_frame
                for p in s.text_frame.paragraphs
            ),
            a,
        )
    elif op in {"create", "append"}:
        for item in a["slides"]:
            slide = deck.slides.add_slide(deck.slide_layouts[1])
            if op == "create":
                for shape in (slide.shapes.title, slide.placeholders[1]):
                    shape.left = round(shape.left * deck.slide_width / 9144000)
                    shape.width = round(shape.width * deck.slide_width / 9144000)
                    shape.top = round(shape.top * deck.slide_height / 6858000)
                    shape.height = round(shape.height * deck.slide_height / 6858000)
            slide.shapes.title.text = item["title"]
            slide.placeholders[1].text = item["text"]
    else:
        raise ValueError
    return _save(deck, "pptx")

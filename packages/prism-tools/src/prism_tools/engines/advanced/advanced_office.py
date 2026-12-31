"""Bounded file operations, Office copy editing and structural conversions."""

from __future__ import annotations

import difflib
import io
import re
import shutil
import subprocess
import tempfile
from collections import Counter
from pathlib import Path, PurePosixPath
from zipfile import ZipFile

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import parse_xml
from docx.oxml.ns import qn
from docx.shared import Inches, Pt
from lxml import etree
from openpyxl import load_workbook
from openpyxl.chart import BarChart, LineChart, Reference
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation
from pptx import Presentation
from pptx.util import Mm
from pypdf import PdfReader

from prism_tools.engines.local import local_office, local_visual, local_zip, word_blocks
from prism_tools.engines.pro import word_front


def _diff(left, right):
    if max(len(left), len(right)) > 3000:
        raise ValueError
    text = "\n".join(difflib.unified_diff(left, right, fromfile="original", tofile="updated", lineterm=""))
    return {"changed": left != right, "diff": text[:24000], "truncated": len(text) > 24000}


def files(op, a, paths, inputs):
    if op == "inventory":
        return {
            "items": [{"path": p, "bytes": len(b)} for p, b in zip(paths, inputs, strict=True)],
            "total_bytes": sum(map(len, inputs)),
            "extensions": dict(Counter(PurePosixPath(p).suffix.lower() for p in paths)),
        }
    if op == "merge":
        return "bin", b"".join(inputs)
    if op == "text_diff":
        return _diff(*(b.decode("utf-8-sig").splitlines(keepends=True) for b in inputs))
    if op == "transcode":
        return "txt", inputs[0].decode(a["source_encoding"]).encode(a["target_encoding"])
    result = {}
    if op == "split":
        step = a["chunk_bytes"]
        if not inputs[0] or len(inputs[0]) > 200 * step:
            raise ValueError
        for i in range(0, len(inputs[0]), step):
            result[f"part-{i // step + 1:04d}.bin"] = inputs[0][i : i + step]
    else:
        for path, body in zip(paths, inputs, strict=True):
            p = PurePosixPath(path)
            if op == "rename_batch":
                if "/" in a["new"] or "\\" in a["new"]:
                    raise ValueError
                name = str(p.with_name(p.name.replace(a["old"], a["new"])))
            elif op == "classify":
                name = (p.suffix[1:].lower() or "_other") + "/" + path
            else:
                raise ValueError
            if name in result:
                raise ValueError
            result[name] = body
    return "zip", local_zip._pack(result)[0][1]


def _fill(paragraphs, mapping):
    pattern = re.compile("|".join(re.escape(k) for k in sorted(mapping, key=len, reverse=True)))
    remaining = 1_000_000
    count = 0

    def sub(match):
        nonlocal remaining, count
        value = mapping[match.group()]
        remaining -= len(value)
        if remaining < 0:
            raise ValueError
        count += 1
        return value

    for p in paragraphs:
        for run in p.runs:
            text = pattern.sub(sub, run.text)
            if text != run.text:
                run.text = text
    if not count:
        raise ValueError


def _image(body):
    buf = io.BytesIO()
    local_visual._pictures([body])[0][0].save(buf, "PNG")
    buf.seek(0)
    return buf


def _place_figure(doc, image):
    caption = ""
    for p in doc.paragraphs:
        marker = re.fullmatch(r"\{\{picture(?:[:：]([^{}\n]{1,90}))?\}\}", p.text.strip())
        if marker and not p._p.xpath("./*[not(self::w:pPr or self::w:r)] | .//w:drawing | .//w:fldChar"):
            caption = (marker[1] or "").strip()
            p.clear()
            break
    else:
        p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.first_line_indent = Pt(0)
    p.paragraph_format.line_spacing = 1.0
    shape = p.add_run().add_picture(image)
    limits = [(Inches(6.3), Inches(8))]
    for s in doc.sections:
        if s.page_width and s.page_height:
            limits.append(
                (
                    s.page_width - (s.left_margin or 0) - (s.right_margin or 0),
                    s.page_height - (s.top_margin or 0) - (s.bottom_margin or 0) - Inches(0.8),
                )
            )
    scale = min(min(w / shape.width, h / shape.height) for w, h in limits)
    if scale <= 0:
        raise ValueError
    shape.width, shape.height = round(shape.width * scale), round(shape.height * scale)
    if caption:
        shape._inline.docPr.set("descr", caption)
        p.paragraph_format.keep_with_next = True
        note = doc.add_paragraph(caption, style="Caption" if "Caption" in doc.styles else None)
        note.alignment = WD_ALIGN_PARAGRAPH.CENTER
        note.paragraph_format.keep_with_next = False
        note.paragraph_format.keep_together = True
        p._p.addnext(note._p)


def word(op, a, inputs):
    doc = Document(local_office._source(inputs[0]))
    if op == "headings":
        return {
            "headings": [
                {"style": p.style.name, "text": p.text[:256]}
                for p in doc.paragraphs
                if p.style and p.style.name.startswith(("Heading", "Title"))
            ][:500]
        }
    if op == "compare":
        other = Document(local_office._source(inputs[1]))
        return _diff([p.text for p in doc.paragraphs], [p.text for p in other.paragraphs])
    if op == "template":
        paragraphs = list(doc.paragraphs)
        for table in doc.tables:
            for row in table.rows:
                for cell in row.cells:
                    paragraphs.extend(cell.paragraphs)
        _fill(paragraphs, a["replacements"])
    elif op == "header_footer":
        for section in doc.sections:
            section.header.paragraphs[0].text = a["header"]
            section.footer.paragraphs[0].text = a["footer"]
    elif op == "picture":
        _place_figure(doc, _image(inputs[1]))
    else:
        raise ValueError
    return local_office._save(doc, "docx")


def excel(op, a, inputs):
    book = load_workbook(local_office._source(inputs[0]), keep_links=False)
    if sum(s.max_row * s.max_column for s in book.worksheets) > 100000:
        raise ValueError
    if op == "stack":
        if len(book.worksheets) < 2 or a["sheet"].casefold() in {k.casefold() for k in book.sheetnames}:
            raise ValueError
        originals = list(book.worksheets)
        target = book.create_sheet(a["sheet"])
        header = None
        for src in originals:
            rows = src.iter_rows()
            first = next(rows)
            labels = [c.value for c in first]
            if header is None:
                header = labels
                target.append(labels)
            if labels != header or any(c.data_type == "f" for c in first):
                raise ValueError
            for row in rows:
                if any(c.data_type == "f" for c in row):
                    raise ValueError
                target.append([c.value for c in row])
        for row in target:
            for cell in row:
                if isinstance(cell.value, str):
                    cell.data_type = "s"
        return local_office._save(book, "xlsx")
    ws = book[a["sheet"]]
    if op == "formulas":
        formulas = [
            {"cell": c.coordinate, "formula": str(c.value)[:1024]} for row in ws for c in row if c.data_type == "f"
        ]
        return {"formulas": formulas[:200], "total": len(formulas)}
    if op == "freeze":
        ws.freeze_panes = ws.cell(a["row"], a["column"]).coordinate
    elif op == "filter":
        ws.auto_filter.ref = ws.dimensions
    elif op == "style":
        for col in ws.columns:
            col[0].font = Font(bold=True, color="FFFFFF")
            col[0].fill = PatternFill("solid", fgColor="155E75")
            ws.column_dimensions[get_column_letter(col[0].column)].width = min(
                60, max(12, max(len(str(c.value)) for c in col) * 1.5 + 2)
            )
    elif op == "chart":
        if max(a["column"], a["series"]) > ws.max_column or ws.max_row < 2:
            raise ValueError
        chart = BarChart() if a["chart_type"] == "bar" else LineChart()
        chart.title = a["title"]
        chart.add_data(Reference(ws, min_col=a["series"], min_row=1, max_row=ws.max_row), titles_from_data=True)
        chart.set_categories(Reference(ws, min_col=a["column"], min_row=2, max_row=ws.max_row))
        ws.add_chart(chart, get_column_letter(min(ws.max_column + 2, 16384)) + "2")
    elif op == "validation":
        options = ",".join(a["choices"])
        if len(options) > 250 or any(any(c in s for c in ',"\r\n') for s in a["choices"]):
            raise ValueError
        dv = DataValidation(type="list", formula1='"' + options + '"', allow_blank=True, showErrorMessage=True)
        letter = get_column_letter(a["column"])
        dv.add(f"{letter}2:{letter}{max(1000, ws.max_row)}")
        ws.add_data_validation(dv)
    else:
        raise ValueError
    return local_office._save(book, "xlsx")


def ppt(op, a, inputs):
    deck = Presentation(local_office._source(inputs[0]))
    if op == "outline":
        return {
            "titles": [s.shapes.title.text[:256] if s.shapes.title is not None else "" for s in deck.slides][:500]
        }
    if op == "template":
        _fill(
            (
                p
                for s in deck.slides
                for shape in s.shapes
                if shape.has_text_frame
                for p in shape.text_frame.paragraphs
            ),
            a["replacements"],
        )
    elif op == "set_notes":
        deck.slides[a["page"] - 1].notes_slide.notes_text_frame.text = a["text"]
    elif op == "picture":
        slide = deck.slides[a["page"] - 1]
        shape = slide.shapes.add_picture(_image(inputs[1]), Mm(a["x"]), Mm(a["y"]), width=Mm(a["width"]))
        if shape.left + shape.width > deck.slide_width or shape.top + shape.height > deck.slide_height:
            raise ValueError
    elif op == "table":
        slide = deck.slides.add_slide(deck.slide_layouts[5])
        slide.shapes.title.text = a["title"]
        rows = a["rows"]
        table = slide.shapes.add_table(
            len(rows), max(map(len, rows)), Mm(10), Mm(40), deck.slide_width - Mm(20), deck.slide_height - Mm(52)
        ).table
        for i, line in enumerate(rows):
            for j, value in enumerate(line):
                table.cell(i, j).text = "" if value is None else str(value)
    else:
        raise ValueError
    return local_office._save(deck, "pptx")


def _chart_preview(body):
    # Remove chart workbooks from the render-only copy. The standard safety
    # scan below still checks every part that reaches the converter.
    with ZipFile(local_office._source(body)) as src:
        books = {k for k in src.namelist() if re.fullmatch(r"word/embeddings/PrismData[0-9]+\.xlsx", k)}
        if not books:
            return body
        result = io.BytesIO()
        removed = set()
        with ZipFile(result, "w") as out:
            for key in src.namelist():
                if key in books:
                    continue
                blob = src.read(key)
                if re.fullmatch(r"word/charts/_rels/prism[0-9]+\.xml\.rels", key):
                    rels = parse_xml(blob)
                    if len(rels) != 1 or rels[0].get("TargetMode", "Internal") != "Internal":
                        raise ValueError
                    target = rels[0].get("Target", "")
                    if not re.fullmatch(r"\.\./embeddings/PrismData[0-9]+\.xlsx", target):
                        raise ValueError
                    removed.add("word/" + target[3:])
                    continue
                if re.fullmatch(r"word/charts/prism[0-9]+\.xml", key):
                    chart = parse_xml(blob)
                    for link in chart.findall(qn("c:externalData")):
                        chart.remove(link)
                    blob = etree.tostring(chart, encoding="UTF-8")
                out.writestr(key, blob)
        if removed != books:
            raise ValueError
        return result.getvalue()


def _office_pdf(ext, body, *, word_converter=None):
    if ext == ".docx":
        body = _chart_preview(body)
    has_contents = False
    with ZipFile(local_office._source(body)) as archive:
        for key in archive.namelist():
            if any(x in key.lower() for x in ("embeddings/", "externallinks/", "connections.xml", "activex/")):
                raise ValueError
            if key.endswith((".rels", ".xml")):
                raw = archive.read(key).replace(b"\0", b"").lower()
                if ext == ".docx" and key == "word/document.xml":
                    has_contents = b"pageref prismchapter" in raw
                if any(
                    tag in raw
                    for tag in (
                        b"external",
                        b"ddeauto",
                        b"includetext",
                        b"includepicture",
                        b"webservice(",
                        b"file://",
                    )
                ):
                    raise ValueError
    if has_contents:
        doc = Document(local_office._source(body))
        if word_front.prepare_pdf(doc):
            body = local_office._save(doc, "docx")[1]
    program = shutil.which("soffice")
    if not program:
        raise FileNotFoundError
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        source = root / ("source" + ext)
        source.write_bytes(body)
        if ext == ".docx" and word_converter and word_converter(program, source):
            result = source.with_suffix(".pdf")
            if result.stat().st_size > 16 * 1024**2:
                raise ValueError
            return "pdf", result.read_bytes()
        subprocess.run(
            [
                program,
                "-env:UserInstallation=" + (root / "profile").as_uri(),
                "--headless",
                "--norestore",
                "--convert-to",
                "pdf",
                "--outdir",
                tmp,
                str(source),
            ],
            cwd=tmp,
            timeout=50,
            check=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        result = root / "source.pdf"
        if result.stat().st_size > 16 * 1024**2:
            raise ValueError
        return "pdf", result.read_bytes()


def convert(op, a, inputs):
    body = inputs[0]
    if op == "office_pdf":
        return _office_pdf(Path(a["path"]).suffix.lower(), body)
    if op == "markdown_word":
        doc = Document()
        text = body.decode("utf-8-sig")
        if len(text.splitlines()) > 5000:
            raise ValueError
        local_office._word_layout(doc)
        word_blocks.write_blocks(doc, text)
        return local_office._save(doc, "docx")
    if op == "word_markdown":
        lines = []
        for p in Document(local_office._source(body)).paragraphs:
            style = p.style.name if p.style else ""
            head = re.match(r"Heading ([1-6])", style)
            prefix = (
                "#" * int(head[1]) + " "
                if head
                else "- "
                if style == "List Bullet"
                else "# "
                if style == "Title"
                else ""
            )
            lines.append(prefix + p.text)
        return "md", "\n\n".join(lines).encode()
    if op == "ppt_markdown":
        deck = Presentation(local_office._source(body))
        return "md", "\n\n".join(
            f"## {i}\n\n" + "\n\n".join(shape.text for shape in s.shapes if shape.has_text_frame)
            for i, s in enumerate(deck.slides, 1)
        ).encode()
    if op == "pdf_text":
        reader = PdfReader(io.BytesIO(body))
        if reader.is_encrypted or len(reader.pages) > 500:
            raise ValueError
        return "txt", "\n\f\n".join(p.extract_text() for p in reader.pages).encode()
    raise ValueError

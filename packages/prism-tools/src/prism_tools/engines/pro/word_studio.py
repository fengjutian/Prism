"""Word authoring operations on an already-authorized document."""

import math
import re
import unicodedata
from io import BytesIO

from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.opc.part import Part
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import qn
from docx.shared import Mm, Pt, RGBColor, Twips
from lxml import etree
from openpyxl import Workbook
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE

CHARTS = {
    "add_chart": XL_CHART_TYPE.COLUMN_CLUSTERED,
    "line_chart": XL_CHART_TYPE.LINE,
    "pie_chart": XL_CHART_TYPE.PIE,
}
_C = "http://schemas.openxmlformats.org/drawingml/2006/chart"
_CHART = "application/vnd.openxmlformats-officedocument.drawingml.chart+xml"
_BOOK = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _editable(p):
    return not p._p.xpath("./*[not(self::w:r or self::w:pPr)] | ./w:r/*[not(self::w:t or self::w:rPr)]")


def context(doc, index):
    paragraphs = doc.paragraphs
    if not 1 <= index <= max(1, len(paragraphs)):
        raise ValueError
    items = [
        {
            "index": i,
            "text": p.text[:1600],
            "truncated": len(p.text) > 1600,
            "style": p.style.name if p.style else "",
            "editable": _editable(p),
            "has_drawing": bool(p._p.xpath(".//w:drawing")),
        }
        for i, p in enumerate(paragraphs[index - 1 : index + 19], index)
    ]
    return {
        "paragraphs": items,
        "total": len(paragraphs),
        "next_index": index + 20 if index + 19 < len(paragraphs) else None,
    }


def edit(doc, args):
    index, old, new = args["index"], args["old"], args["new"]
    ps = doc.paragraphs
    if not old or not 1 <= index <= len(ps) or "\n" in new or "\r" in new:
        raise ValueError
    p = ps[index - 1]
    start = p.text.find(old)
    if not _editable(p) or start < 0 or p.text.find(old, start + 1) >= 0:
        raise ValueError
    stop = start + len(old)
    pos = 0
    for run in p.runs:
        text = run.text
        end = pos + len(text)
        if pos < stop and end > start:
            run.text = text[: max(0, start - pos)] + (new if pos <= start else "") + text[max(0, stop - pos) :]
        pos = end


def _place_trailing_table(doc):
    """Match trailing tables before moving any, so ambiguity cannot depend on order."""
    if len(doc.sections) != 1:
        return
    refs = [
        p for p in doc.paragraphs
        if p.text.strip().startswith("下表")
        and p._p.xpath("following-sibling::*[1][self::w:p]/w:pPr/w:pStyle[starts-with(@w:val,'Heading')]")
    ]
    if not refs:
        return
    matches = {ref: [] for ref in refs}
    for table in reversed(doc.tables):
        if table._tbl.xpath("following-sibling::*[1][not(self::w:sectPr or self::w:tbl)]"):
            break
        if len(table.rows) < 2:
            continue
        labels = [cell.text.strip() for cell in table.rows[0].cells]
        if len(set(labels)) < 3 or not all(0 < len(label) <= 12 for label in labels):
            continue
        candidates = [ref for ref in refs if any(len(s) >= 2 and s in ref.text for s in labels)]
        for ref in candidates:
            matches[ref].append(table if len(candidates) == 1 else None)
    for ref, tables in matches.items():
        if len(tables) != 1 or tables[0] is None:
            continue
        table = tables[0]
        ref._p.addnext(table._tbl)
        ref.paragraph_format.keep_with_next = True
        props = table.rows[0]._tr.get_or_add_trPr()
        if props.find(qn("w:tblHeader")) is None:
            props.append(OxmlElement("w:tblHeader"))


def _wrap_cost(lengths, width):
    # Allow for cell padding and a half-em per Latin unit at 10 pt.
    capacity = max(1, (width - Mm(4).twips) // 100)
    return sum(
        ((n - 1) // capacity) * 3 + int((n - 1) % capacity < 2)
        for n in lengths if n > capacity
    )


def _balance_columns(table):
    """Distribute the existing grid width without overriding custom layouts."""
    count = len(table.columns)
    if not table.autofit or not 2 <= count <= 10 or len(table.rows) < 2:
        return
    if table._tbl.xpath(
        ".//w:gridSpan | .//w:vMerge | .//w:hMerge | .//w:tbl | .//w:drawing | .//w:pict"
        " | ./w:tblPr/w:tblW[@w:type!='auto']"
    ):
        return
    grid = [col.width.twips if col.width else 0 for col in table.columns]
    if min(grid) < Mm(16).twips or max(grid) - min(grid) > 1:
        return
    rows = []
    weights = [0.0] * count
    lengths = [[] for _ in grid]
    minimum = [max(Mm(16).twips, w * 4 // 5) for w in grid]
    for index, row in enumerate(table.rows):
        cells = row.cells
        if len(cells) != count:
            return
        rows.append(cells)
        for i, cell in enumerate(cells):
            if cell.width is None or abs(cell.width.twips - grid[i]) > 1:
                return
            # Count full-width characters as two Latin units. Cap outliers.
            units = sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in cell.text[:80])
            weights[i] += min(40, units)
            if index < 100:
                lengths[i].append(units)
            if index == 0:
                minimum[i] = max(minimum[i], min(grid[i], Mm(5 + 1.85 * units).twips))
    remaining = sum(grid) - sum(minimum)
    if not remaining or not sum(weights):
        return
    widths = [base + round(remaining * w / sum(weights)) for base, w in zip(minimum, weights, strict=True)]
    widths[weights.index(max(weights))] += sum(grid) - sum(widths)
    # Try whole-character transfers, accepting only a strict reduction in wrapping.
    for _ in range(10):
        best = (0, 0, 0, 0)
        costs = [_wrap_cost(lengths[i], width) for i, width in enumerate(widths)]
        for delta in (100, 200, 300, 400):
            gains = [costs[i] - _wrap_cost(lengths[i], w + delta) for i, w in enumerate(widths)]
            for i, w in enumerate(widths):
                if w - delta < minimum[i]:
                    continue
                loss = _wrap_cost(lengths[i], w - delta) - costs[i]
                for j, gain in enumerate(gains):
                    if i != j and gain - loss > best[0]:
                        best = (gain - loss, i, j, delta)
        improvement, donor, receiver, amount = best
        if not improvement:
            break
        widths[donor] -= amount
        widths[receiver] += amount
    if max(widths) - min(widths) < Mm(3).twips:
        return
    table.autofit = False
    for i, width in enumerate(widths):
        table.columns[i].width = Twips(width)
        for cells in rows:
            cells[i].width = Twips(width)


def design(doc, accent):
    for name in ("Normal", "Body Text"):
        fmt = doc.styles[name].paragraph_format
        fmt.line_spacing = 1.25
        fmt.space_after = Pt(4)
    in_chapter = False
    for paragraph in doc.paragraphs:
        style = paragraph.style.style_id
        if style in {"Title", "Heading1"}:
            in_chapter = style == "Heading1"
        elif (
            in_chapter and style == "BodyText"
            and re.fullmatch(r"[\u4e00-\u9fff（）]{2,16}：", paragraph.text)
            and not paragraph._p.xpath("./w:pPr/w:numPr")
        ):
            paragraph.paragraph_format.keep_with_next = True
            paragraph.paragraph_format.space_before = Pt(6)
            for run in paragraph.runs:
                if run.bold is None:
                    run.bold = True
                if run.font.color.rgb is None:
                    run.font.color.rgb = accent
        elif (
            in_chapter
            and style == "BodyText"
            and not paragraph._p.xpath("./w:pPr/w:numPr")
            and re.fullmatch(r"[一二三四五六七八九十]{1,3}、[\u4e00-\u9fffA-Za-z0-9（） ]{2,24}", paragraph.text)
        ):
            paragraph.style = "Heading 2"
    for name in ("Title", "Caption", "Quote"):
        if name not in doc.styles:
            continue
        s = doc.styles[name]
        s.font.color.rgb = accent
        if name == "Title":
            s.font.bold = True
            s.font.size = Pt(max(22, doc.styles["Heading 1"].font.size.pt + 3))
        elif name == "Quote":
            s.paragraph_format.left_indent = Mm(6)
            s.paragraph_format.space_before = Pt(8)
        else:
            s.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
            s.font.size = Pt(10)
    _place_trailing_table(doc)
    for table in doc.tables:
        _balance_columns(table)
        for i, row in enumerate(table.rows):
            props = row._tr.get_or_add_trPr()
            if props.find(qn("w:cantSplit")) is None:
                props.insert_element_before(OxmlElement("w:cantSplit"), "w:trHeight", "w:tblHeader")
            flag = props.find(qn("w:tblHeader"))
            header = flag is not None and flag.get(qn("w:val")) not in {"0", "false", "off"}
            for cell in row.cells:
                props = cell._tc.get_or_add_tcPr()
                for old in props.findall(qn("w:shd")):
                    props.remove(old)
                shade = OxmlElement("w:shd")
                shade.set(qn("w:fill"), str(accent) if header else ("F1F5F9" if i % 2 else "FFFFFF"))
                props.append(shade)
                for p in cell.paragraphs:
                    p.paragraph_format.line_spacing = 1.1
                    if header:
                        p.paragraph_format.keep_with_next = True
                    p.paragraph_format.space_before = p.paragraph_format.space_after = Pt(4)
                    for run in p.runs:
                        if run.font.size is None and len(table.columns) >= 5:
                            run.font.size = Pt(10)
                        if header:
                            run.bold = True
                            run.font.color.rgb = RGBColor.from_string("FFFFFF")


def _workbook(title, labels, values):
    wb = Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    for i, label in enumerate([title, *labels], 1):
        cell = ws.cell(i, 2 if i == 1 else 1, label)
        cell.data_type = "s"
        if i > 1:
            ws.cell(i, 2, values[i - 2])
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def add_chart(doc, op, args):
    title, labels, values = args["title"], args["labels"], args["amounts"]
    if not 1 <= len(labels) == len(values) <= 100 or not all(math.isfinite(v) and abs(v) <= 1e12 for v in values):
        raise ValueError
    if op == "pie_chart" and (min(values) < 0 or not any(values)):
        raise ValueError
    data = CategoryChartData()
    data.categories = labels
    data.add_series(title, values)
    chart = parse_xml(data.xml_bytes(CHARTS[op]))
    chart.find(f".//{{{_C}}}autoTitleDeleted").set("val", "1")
    if op == "pie_chart":
        pie = chart.find(f".//{{{_C}}}pieChart")
        details = OxmlElement("c:dLbls")
        for name in ("showCatName", "showPercent"):
            item = OxmlElement("c:" + name)
            item.set("val", "1")
            details.append(item)
        pie.find(qn("c:ser")).addnext(details)
    for node in chart.iter(qn("a:defRPr")):
        node.set("sz", "1050")
    pkg = doc.part.package
    book = Part(
        pkg.next_partname("/word/embeddings/PrismData%d.xlsx"), _BOOK, _workbook(title, labels, values), pkg
    )
    part = Part(pkg.next_partname("/word/charts/prism%d.xml"), _CHART, None, pkg)
    link = OxmlElement("c:externalData")
    link.set(qn("r:id"), part.relate_to(book, RT.PACKAGE))
    update = OxmlElement("c:autoUpdate")
    update.set("val", "0")
    link.append(update)
    chart.append(link)
    part._blob = etree.tostring(chart, encoding="UTF-8", xml_declaration=True)
    rel = doc.part.relate_to(part, RT.CHART)
    p = next((p for p in doc.paragraphs if p.text.strip() == "{{chart}}" and _editable(p)), None)
    if p is None:
        p = doc.add_paragraph()
    p.clear()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.line_spacing = 1.0
    p.paragraph_format.keep_with_next = True
    width = min(
        [Mm(155)]
        + [s.page_width - (s.left_margin or 0) - (s.right_margin or 0) for s in doc.sections if s.page_width]
    )
    if width <= 0:
        raise ValueError
    drawing = OxmlElement("w:drawing")
    inline = OxmlElement("wp:inline")
    drawing.append(inline)
    extent = OxmlElement("wp:extent")
    extent.set("cx", str(width))
    extent.set("cy", str(round(width * 0.57)))
    inline.append(extent)
    props = OxmlElement("wp:docPr")
    props.set("id", str(doc.part.next_id))
    props.set("name", title)
    props.set("descr", title)
    inline.append(props)
    graphic = OxmlElement("a:graphic")
    graphic_data = OxmlElement("a:graphicData")
    graphic_data.set("uri", _C)
    ref = OxmlElement("c:chart")
    ref.set(qn("r:id"), rel)
    graphic_data.append(ref)
    graphic.append(graphic_data)
    inline.append(graphic)
    p.add_run()._r.append(drawing)
    caption = doc.add_paragraph(title, style="Caption" if "Caption" in doc.styles else None)
    caption.alignment = WD_ALIGN_PARAGRAPH.CENTER
    caption.paragraph_format.keep_with_next = False
    p._p.addnext(caption._p)

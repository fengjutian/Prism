"""Native Word blocks shared by document creation, imports and report chapters."""

import re
from math import sqrt
from unicodedata import east_asian_width

from docx.enum.style import WD_STYLE_TYPE
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Mm, Pt, RGBColor

_INLINE = re.compile(r"(`[^`\n]+`|\*\*[^*\n]+\*\*|(?<!\*)\*[^*\s][^*\n]*\*(?!\*))")
_BLOCK = re.compile(r"(#{1,6}|[-*+]|[0-9]{1,9}[.)]|>)[ \t]+(\S.*)")
_NUMBER = re.compile(r"[+-]?[¥￥$€]?[\d,]+(?:\.\d+)?%?")
_ALIGN = {"left": WD_ALIGN_PARAGRAPH.LEFT, "right": WD_ALIGN_PARAGRAPH.RIGHT, "center": WD_ALIGN_PARAGRAPH.CENTER}
_CELL_STYLE = "Prism Table Text"


def prepare_generated_styles(doc):
    """Install defaults only on new documents; the named style survives chapter saves."""
    normal = doc.styles["Normal"]
    accent = doc.styles["Heading 1"].font.color.rgb
    cell = doc.styles.add_style(_CELL_STYLE, WD_STYLE_TYPE.PARAGRAPH)
    cell.base_style = normal
    cell.font.size = Pt(10)
    cell.paragraph_format.line_spacing = 1.12
    cell.paragraph_format.widow_control = False
    for name in ("Normal", "Body Text", "List Bullet", "List Number"):
        fmt = doc.styles[name].paragraph_format
        is_list = name.startswith("List")
        fmt.line_spacing = 1.18 if is_list else 1.28
        fmt.space_after = Pt(3 if is_list else 6)
        fmt.widow_control = True
    for name, gap in (("Title", 0), ("Heading 1", 14), ("Heading 2", 10), ("Heading 3", 8)):
        style = doc.styles[name]
        fmt = style.paragraph_format
        fmt.keep_together = fmt.keep_with_next = True
        fmt.space_before = Pt(gap)
        fmt.space_after = Pt(12 if name == "Title" else 5)
        if name == "Title":
            style.font.bold = True
            style.font.color.rgb = accent
            style.font.size = Pt(24)
            fonts = style.element.get_or_add_rPr().get_or_add_rFonts()
            fonts.attrib.pop(qn("w:eastAsiaTheme"), None)
            fonts.set(qn("w:eastAsia"), "Microsoft YaHei")
            for border in style.element.get_or_add_pPr().findall(qn("w:pBdr")):
                style.element.pPr.remove(border)


def _runs(p, text, *, header=False):
    for i, token in enumerate(_INLINE.split(text)):
        if not token:
            continue
        if not i % 2:
            run = p.add_run(token)
        elif token.startswith("`"):
            run = p.add_run(token[1:-1])
            run.font.name = "Consolas"
        elif token.startswith("**"):
            run = p.add_run(token[2:-2])
            run.bold = True
        else:
            run = p.add_run(token[1:-1])
            run.italic = True
        if header:
            run.bold = True
            run.font.color.rgb = RGBColor.from_string("FFFFFF")


def _cells(line):
    line = line.strip()
    if "|" not in line or line.count("|") > 34:
        return []
    line = line.removeprefix("|")
    if line.endswith("|") and not line.endswith(r"\|"):
        line = line[:-1]
    return [x.strip().replace(r"\|", "|") for x in re.split(r"(?<!\\)\|", line)]


def _table_at(lines, index):
    if index + 1 >= len(lines) or "|" not in lines[index]:
        return None
    header = _cells(lines[index])
    rules = _cells(lines[index + 1])
    if not 2 <= len(header) == len(rules) <= 32 or not all(re.fullmatch(":?-{3,}:?", x) for x in rules):
        return None
    align = [
        "center"
        if x.startswith(":") and x.endswith(":")
        else "right"
        if x.endswith(":")
        else "left"
        if x.startswith(":")
        else None
        for x in rules
    ]
    rows = [header]
    end = index + 2
    while end < len(lines) and "|" in lines[end]:
        row = _cells(lines[end])
        if len(row) != len(header):
            break
        rows.append(row)
        end += 1
    return rows, align, end


def add_table(doc, rows, align=None, *, header=True):
    count = max(len(row) for row in rows)
    if not count or len(rows) * count > 10000:
        raise ValueError
    values = [[str(x) if x is not None else "" for x in row] + [""] * (count - len(row)) for row in rows]
    section = doc.sections[-1]
    width = (section.page_width or Mm(210)) - sum(
        margin if margin is not None else Mm(25) for margin in (section.left_margin, section.right_margin)
    )
    weights = []
    units = []
    for j in range(count):
        longest = max(sum(2 if east_asian_width(c) in "WF" else 1 for c in row[j][:60]) for row in values)
        units.append(longest)
        weights.append(sqrt(min(48, max(5, longest))))
    total = sum(weights)
    generated = _CELL_STYLE in doc.styles
    accent = doc.styles["Heading 1"].font.color.rgb if generated and "Heading 1" in doc.styles else None
    header_fill = str(accent) if accent is not None else "214765"
    widths = [round(width * weight / total) for weight in weights]
    if generated and count > 1:
        # Avoid a lone wrapped character in short labels and dates. Reserve room
        # for prose first, and retain weighted widths when the grid is crowded.
        minimum = [Pt(12 + 5.2 * min(16, max(6, n))) for n in units]
        spare = width - sum(minimum)
        if spare >= 0:
            extra = [max(0, n - 16) for n in units]
            shares = extra if any(extra) else weights
            scale = spare / sum(shares)
            widths = [round(base + share * scale) for base, share in zip(minimum, shares, strict=True)]
    table = doc.add_table(rows=len(rows), cols=count)
    table.autofit = False
    if "Table Grid" in doc.styles:
        table.style = "Table Grid"
    for col, size in zip(table.columns, widths, strict=True):
        col.width = size
    borders = OxmlElement("w:tblBorders")
    for side in ("top", "left", "bottom", "right", "insideH", "insideV"):
        edge = OxmlElement("w:" + side)
        for key, val in (("val", "single"), ("sz", "4"), ("color", "D5DFE7")):
            edge.set(qn("w:" + key), val)
        borders.append(edge)
    table._tbl.tblPr.insert_element_before(borders, "w:tblLayout", "w:tblLook")
    for i, row in enumerate(table.rows):
        top = header and i == 0
        props = row._tr.get_or_add_trPr()
        if max(map(len, values[i])) < 240:
            props.append(OxmlElement("w:cantSplit"))
        if top:
            props.append(OxmlElement("w:tblHeader"))
        for j, cell in enumerate(row.cells):
            value = values[i][j]
            cell.width = table.columns[j].width
            shade = OxmlElement("w:shd")
            shade.set(qn("w:fill"), header_fill if top else "F1F6FA" if i % 2 == 0 else "FFFFFF")
            cell._tc.get_or_add_tcPr().append(shade)
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
            p = cell.paragraphs[0]
            if generated:
                p.style = _CELL_STYLE
            fmt = p.paragraph_format
            fmt.space_before = fmt.space_after = Pt(4)
            fmt.first_line_indent = Pt(0)
            fmt.keep_with_next = top and len(rows) > 1
            direction = align[j] if align else None
            p.alignment = _ALIGN[direction or ("right" if _NUMBER.fullmatch(value) else "left")]
            if align is None:
                run = p.add_run(value)
                if top:
                    run.bold = True
                    run.font.color.rgb = RGBColor.from_string("FFFFFF")
            else:
                _runs(p, value, header=top)
    return table


def _list_id(doc, style, start):
    ids = doc.styles[style].element.xpath("./w:pPr/w:numPr/w:numId/@w:val")
    if not ids or not any(rel.reltype == RT.NUMBERING for rel in doc.part.rels.values()):
        return None
    nums = doc.part.numbering_part.element
    abstract = nums.xpath(f"./w:num[@w:numId='{int(ids[0])}']/w:abstractNumId/@w:val")
    if not abstract:
        return None
    item = nums.add_num(int(abstract[0]))
    item.add_lvlOverride(ilvl=0).add_startOverride(start)
    return item.numId


def write_blocks(doc, text, *, anchor=None):
    """Insert before a chapter placeholder, or append. Never alter existing styles."""
    lines = text.splitlines()
    styles = {s.name for s in doc.styles if s.type == WD_STYLE_TYPE.PARAGRAPH}
    generated = _CELL_STYLE in styles
    base = "Body Text" if anchor is not None and "Body Text" in styles else None
    index = 0
    numbering = None
    while index < len(lines):
        line = lines[index]
        table = _table_at(lines, index)
        if table:
            rows, align, index = table
            block = add_table(doc, rows, align)
            if anchor is not None:
                anchor._p.addprevious(block._tbl)
            numbering = None
            continue
        index += 1
        if (generated or anchor is not None) and not line.strip():
            continue
        p = anchor.insert_paragraph_before() if anchor is not None else doc.add_paragraph()
        if line.strip().startswith("```"):
            numbering = None
            end = index
            while end < len(lines) and lines[end].strip() != "```":
                end += 1
            code = lines[index:end] if end < len(lines) else lines[index - 1 :]
            index = end + 1
            run = p.add_run("\n".join(code))
            run.font.name = "Consolas"
            run.font.size = Pt(10)
            p.paragraph_format.left_indent = Mm(5)
            shade = OxmlElement("w:shd")
            shade.set(qn("w:fill"), "F1F5F8")
            p._p.get_or_add_pPr().insert_element_before(shade, "w:ind")
            continue
        marker, content = m.groups() if (m := _BLOCK.fullmatch(line)) else ("", line)
        if not marker[:1].isdigit():
            numbering = None
        if marker.startswith("#"):
            style = f"Heading {max(2 if anchor is not None else 1, len(marker))}"
        elif marker == ">":
            style = "Quote"
        elif marker[:1].isdigit():
            style = "List Number"
            if numbering is None and style in styles:
                numbering = _list_id(doc, style, int(marker[:-1]))
            if numbering is None:
                style = None
        elif marker:
            style = "List Bullet"
        else:
            style = base
        if marker and style not in styles:
            p.add_run(line)
            continue
        if style:
            p.style = style
        if marker.startswith("#"):
            p.paragraph_format.keep_with_next = True
            p.paragraph_format.keep_together = True
        if numbering is not None:
            props = p._p.get_or_add_pPr().get_or_add_numPr()
            props.get_or_add_ilvl().val = 0
            props.get_or_add_numId().val = numbering
        _runs(p, content)
        if (
            generated
            and not marker
            and len(content) <= 60
            and (content.endswith(("：", ":")) or content.startswith(("下表", "如下表")))
        ):
            p.paragraph_format.keep_with_next = True
            p.paragraph_format.space_after = Pt(3)

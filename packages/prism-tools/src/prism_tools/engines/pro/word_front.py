"""Front matter owned by Prism. Leave user-authored TOCs intact."""

import re

from docx.enum.style import WD_STYLE_TYPE
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT, WD_TAB_LEADER
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Mm, Pt

_LABELS = {"technical": "技术方案", "bid": "投标文件", "research": "研究报告"}
_STYLE = "Prism Contents"


def report_cover(doc, title, kind):
    if kind not in _LABELS:
        return
    section = doc.sections[0]
    section.different_first_page_header_footer = True
    section.footer.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.CENTER
    color = doc.styles["Heading 1"].font.color.rgb
    title.paragraph_format.space_before = Mm(57)
    title.paragraph_format.space_after = Pt(18)
    title.paragraph_format.keep_with_next = False
    title.paragraph_format.keep_together = True
    run = title.runs[0]
    run.font.size = Pt(29 if len(title.text) < 45 else 22)
    run.font.bold = True
    run.font.color.rgb = color
    run._r.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), "微软雅黑")
    label = doc.add_paragraph().add_run(_LABELS[kind])
    label.font.size = Pt(15)
    label.font.color.rgb = color
    heading = doc.add_paragraph("目录")
    heading.paragraph_format.page_break_before = True
    heading.paragraph_format.keep_with_next = True
    heading.runs[0].font.size = Pt(20)
    heading.runs[0].bold = True
    heading.runs[0].font.color.rgb = color
    style = doc.styles.add_style(_STYLE, WD_STYLE_TYPE.PARAGRAPH)
    style.base_style = doc.styles["Normal"]
    style.paragraph_format.tab_stops.add_tab_stop(
        section.page_width - section.left_margin - section.right_margin,
        WD_TAB_ALIGNMENT.RIGHT,
        WD_TAB_LEADER.DOTS,
    )
    doc.add_paragraph(style=style)


def _field(p, kind):
    field = OxmlElement("w:fldChar")
    field.set(qn("w:fldCharType"), kind)
    if kind == "begin":
        field.set(qn("w:dirty"), "true")
    p.add_run()._r.append(field)


def refresh_contents(doc):
    if _STYLE not in doc.styles:
        return
    paragraphs = doc.paragraphs
    contents = next((p for p in paragraphs if p.style and p.style.name == _STYLE), None)
    if contents is None:
        return
    headings = [p for p in paragraphs if p.style and p.style.style_id == "Heading1"]
    if not headings:
        return
    headings[0].paragraph_format.page_break_before = True
    contents.clear()
    _field(contents, "begin")
    instruction = OxmlElement("w:instrText")
    instruction.set(qn("xml:space"), "preserve")
    instruction.text = r' TOC \o "1-1" \h \z '
    contents.add_run()._r.append(instruction)
    _field(contents, "separate")
    existing = doc.element.xpath(".//w:bookmarkStart/@w:id")
    next_id = max((int(x) for x in existing if x.isdecimal()), default=0) + 1
    for i, heading in enumerate(headings):
        name = f"PrismChapter{i + 1}"
        # Replacing heading.text removes its old bookmarks.
        if not heading._p.xpath(f"./w:bookmarkStart[@w:name='{name}']"):
            start = OxmlElement("w:bookmarkStart")
            start.set(qn("w:id"), str(next_id))
            start.set(qn("w:name"), name)
            heading._p.get_or_add_pPr().addnext(start)
            end = OxmlElement("w:bookmarkEnd")
            end.set(qn("w:id"), str(next_id))
            heading._p.append(end)
            next_id += 1
        if i:
            contents.add_run().add_break()
        contents.add_run(heading.text + "\t")
        page = OxmlElement("w:fldSimple")
        page.set(qn("w:instr"), f"PAGEREF {name} \\h")
        page.set(qn("w:dirty"), "true")
        contents._p.append(page)
    _field(contents, "end")


def has_toc(doc):
    codes = doc.element.xpath(".//w:fldSimple/@w:instr | .//w:instrText/text()")
    return any(re.match(r"\s*TOC\b", code, re.I) for code in codes)


def prepare_pdf(doc):
    # LibreOffice freezes references nested in the cached result of a TOC.
    # Expose the live PAGEREF fields on the temporary rendering copy only.
    if _STYLE not in doc.styles:
        return False
    for p in doc.paragraphs:
        if not p.style or p.style.name != _STYLE:
            continue
        codes = p._p.xpath("./w:r/w:instrText/text()")
        fields = p._p.xpath("./w:r/w:fldChar/@w:fldCharType")
        refs = p._p.xpath("./w:fldSimple/@w:instr")
        if (
            len(codes) == 1
            and codes[0].strip().startswith("TOC ")
            and fields == ["begin", "separate", "end"]
            and refs
            and all(code.startswith("PAGEREF PrismChapter") for code in refs)
        ):
            for node in p._p.xpath("./w:r/w:fldChar | ./w:r/w:instrText"):
                node.getparent().remove(node)
            return True
    return False

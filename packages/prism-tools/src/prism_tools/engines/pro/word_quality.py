"""Formatting, tracked edits and publication for authorized DOCX inputs."""

import re
from copy import deepcopy
from datetime import UTC, datetime
from io import BytesIO

from docx.enum.style import WD_STYLE_TYPE
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Mm, Pt, RGBColor
from PIL import Image, ImageDraw, ImageFont

from prism_tools.engines.advanced import advanced_media, advanced_office

_ACCENTS = {"default": "263647", "blue": "174A80", "green": "14604D", "warm": "963E20", "dark": "151719"}


def apply_theme(doc, args):
    accent = RGBColor.from_string(_ACCENTS[args["theme"]])
    # Theme presets target reading copy. Use word.style for miniature type.
    points = args["points"] if args["points"] >= 9 else 11
    for name, level in (("Normal", 0), ("Body Text", 0), ("Heading 1", 1), ("Heading 2", 2), ("Heading 3", 3)):
        style = doc.styles[name] if name in doc.styles else doc.styles.add_style(name, WD_STYLE_TYPE.PARAGRAPH)
        style.font.name = args["family"]
        fonts = style.element.get_or_add_rPr().get_or_add_rFonts()
        for key in ("asciiTheme", "hAnsiTheme", "eastAsiaTheme"):
            fonts.attrib.pop(qn("w:" + key), None)
        fonts.set(qn("w:eastAsia"), args["family"])
        style.font.size = Pt(points + (0, 6, 3, 1)[level])
        fmt = style.paragraph_format
        fmt.widow_control = True
        fmt.space_after = Pt(6)
        fmt.line_spacing = 1.2 if level else 1.5
        if level:
            style.font.bold = True
            style.font.color.rgb = accent
            fmt.keep_with_next = True
            fmt.keep_together = True
            fmt.space_before = Pt(14 if level == 1 else 10)
    for section in doc.sections:
        margin = Mm(args["margin"])
        # Keep narrow margins on small custom paper, e.g. labels.
        if margin < Mm(10) and all(
            size and size >= Mm(180) for size in (section.page_width, section.page_height)
        ):
            margin = Mm(20)
        if any(size and size <= 2 * margin for size in (section.page_width, section.page_height)):
            raise ValueError
        section.left_margin = section.right_margin = section.top_margin = section.bottom_margin = margin


def _fragment(run, text, deleted=False):
    copy = deepcopy(run)
    for child in list(copy):
        if child.tag != qn("w:rPr"):
            copy.remove(child)
    node = OxmlElement("w:delText" if deleted else "w:t")
    node.set(qn("xml:space"), "preserve")
    node.text = text
    copy.append(node)
    return copy


def revise(doc, old, new):
    """Keep formatting of each deleted run and use the first run for the insertion."""
    if not old or old == new or any(c in old + new for c in "\r\n\t"):
        raise ValueError
    body = doc.element.body
    matches = []
    for paragraph in body.iter(qn("w:p")):
        text = "".join(t.text or "" for t in paragraph.iter(qn("w:t")))
        if old not in text:
            continue
        start = text.index(old)
        if matches or text.find(old, start + 1) >= 0:
            raise ValueError
        if any(c.tag not in {qn("w:pPr"), qn("w:r"), qn("w:ins"), qn("w:del")} for c in paragraph):
            raise ValueError
        if any(c.tag not in {qn("w:rPr"), qn("w:t")} for r in paragraph.findall(qn("w:r")) for c in r):
            raise ValueError
        # Offsets include visible insertions. Never edit inside or across an existing change.
        offset = 0
        runs = []
        for child in paragraph:
            length = sum(len(t.text or "") for t in child.iter(qn("w:t")))
            if child.tag in {qn("w:ins"), qn("w:del")}:
                if offset < start + len(old) and offset + length > start:
                    raise ValueError
            elif child.tag == qn("w:r") and offset < start + len(old) and offset + length > start:
                if not runs:
                    local_start = start - offset
                runs.append(child)
            offset += length
        if not runs:
            raise ValueError
        matches.append((paragraph, runs, local_start))
    if not matches:
        raise ValueError
    paragraph, runs, start = matches[0]
    end = start + len(old)
    next_id = 1 + max((int(v) for v in body.xpath(".//@w:id") if v.isdecimal()), default=0)
    stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    deletion, insertion = OxmlElement("w:del"), OxmlElement("w:ins")
    for i, node in enumerate((deletion, insertion), next_id):
        node.set(qn("w:id"), str(i))
        node.set(qn("w:author"), "Prism")
        node.set(qn("w:date"), stamp)
    offset = 0
    for run in runs:
        value = "".join(t.text or "" for t in run.findall(qn("w:t")))
        left, right = max(0, start - offset), min(len(value), end - offset)
        offset += len(value)
        if left >= right:
            continue
        if not len(deletion):
            if left:
                run.addprevious(_fragment(run, value[:left]))
            run.addprevious(deletion)
            if new:
                insertion.append(_fragment(run, new))
                run.addprevious(insertion)
        deletion.append(_fragment(run, value[left:right], deleted=True))
        if right < len(value):
            run.addprevious(_fragment(run, value[right:]))
        paragraph.remove(run)


def _preview(pages, first, engine):
    if not 1 <= first <= len(pages):
        raise ValueError
    count = min(6, len(pages) - first + 1)
    cols = min(2, count)
    sheet = Image.new("RGB", (cols * 720, ((count + 1) // 2) * 960), "#e6ebf1")
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.load_default(size=21)
    for i in range(count):
        page = pages[first + i - 1]
        scale = min(680 / page.rect.width, 890 / page.rect.height)
        pix = page.get_pixmap(matrix=engine.Matrix(scale, scale), colorspace=engine.csRGB, alpha=False)
        x, y = (i % cols) * 720 + 360, (i // cols) * 960
        sheet.paste(
            Image.frombytes("RGB", (pix.width, pix.height), pix.samples),
            (x - pix.width // 2, y + 460 - pix.height // 2),
        )
        draw.text((x, y + 930), f"{first + i} / {len(pages)}", fill="#21334b", font=font, anchor="mm")
    output = BytesIO()
    sheet.save(output, "PNG")
    return "png", output.getvalue()


def publish(op, args, body):
    pdf = advanced_office._office_pdf(".docx", body)
    if op == "export_pdf":
        return pdf
    if op == "render":
        return advanced_media.pdf("render", args, [pdf[1]])
    engine = advanced_media.pymupdf
    if engine is None:
        raise ImportError("PyMuPDF")
    with advanced_media._pdf_lock, engine.open(stream=pdf[1], filetype="pdf") as pages:
        if not 1 <= len(pages) <= 500:
            raise ValueError
        if op == "preview":
            return _preview(pages, args["page"], engine)
        headings = {(page, "".join(title.split())) for _, title, page in pages.get_toc()}
        findings = []
        for number, page in enumerate(pages, 1):
            blocks = page.get_text("blocks", sort=True)
            text = [b for b in blocks if b[4].strip() and b[6] == 0]
            images = [item["bbox"] for item in page.get_image_info()]
            issues = []
            if any(r - x > page.rect.width or b - y > page.rect.height for x, y, r, b in images):
                issues.append("oversized_image")
            if any("\ufffd" in block[4] for block in text):
                issues.append("possible_missing_glyph")
            if any(
                min(a[2], b[2]) - max(a[0], b[0]) > 12
                and min(a[3], b[3]) - max(a[1], b[1]) > 0.5 * min(a[3] - a[1], b[3] - b[1])
                for a, b in zip(text, text[1:], strict=False)
            ):
                issues.append("possible_text_overlap")
            if not text and not images and not page.get_drawings():
                issues.append("blank_page")
            elif (
                text
                and not images
                and all(b[3] < page.rect.height * 0.1 or b[1] > page.rect.height * 0.9 for b in text)
            ):
                issues.append("possible_header_footer_only")
            if any("\ufffd" in block[4] for block in text):
                issues.append("replacement_character")
            if any(re.search(r"(?m)^\s*(?:#{1,6}[ \t]+\S|\|?\s*:?-{3,}:?\s*\|\s*:?-{3,})", b[4]) for b in text):
                issues.append("possible_markdown_residue")
            if any(
                min(x, y, page.rect.width - r, page.rect.height - b) < 3
                for x, y, r, b in [*(block[:4] for block in text), *images]
            ):
                issues.append("near_page_edge")
            main = [b for b in text if b[1] < page.rect.height * 0.94]
            if main and number < len(pages) and (number, "".join(main[-1][4].split())) in headings:
                issues.append("possible_orphan_heading")
            if any(re.search(r"\{\{[^{}]{1,100}\}\}", b[4]) for b in text):
                issues.append("unfilled_placeholder")
            if issues:
                findings.append({"page": number, "issues": issues})
        return {
            "page_count": len(pages),
            "flagged_pages": len(findings),
            "unflagged_page_percent": round(100 * (len(pages) - len(findings)) / len(pages), 1),
            "findings": findings[:100],
            "truncated": len(findings) > 100,
        }

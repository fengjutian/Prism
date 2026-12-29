"""Build, restyle and visually check editable PowerPoint decks in the office executor."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.dml import MSO_FILL
from pptx.enum.shapes import MSO_SHAPE, MSO_SHAPE_TYPE
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.util import Inches, Pt

try:
    import pypdfium2 as pdfium
except ImportError:
    pdfium = None

# Background, foreground, accent, panel, preferred Latin font, cover ornament.
THEMES = {
    "business": ("F6F9FC", "132C48", "00685D", "E0EFEF", "Carlito", "rule"),
    "tech": ("101C31", "F3F9FF", "58DECF", "1C3350", "Liberation Sans", "rail"),
    "minimal": ("FFFFFF", "202124", "494BB2", "EFEFFB", "Liberation Sans", "rule"),
    "academic": ("FAF7F0", "322D2B", "873D36", "EEE6DA", "Liberation Serif", "rail"),
    "pitch": ("291641", "FFF9FE", "FFC87D", "452557", "Carlito", "band"),
    "training": ("F4FAFF", "183553", "1456AC", "DFEDFF", "Carlito", "band"),
}

rgb = RGBColor.from_string


def paint(fill, color):
    fill.solid()
    fill.fore_color.rgb = rgb(color)


def block(slide, rect, fill, kind=MSO_SHAPE.RECTANGLE):
    shape = slide.shapes.add_shape(kind, *(Inches(n) for n in rect))
    paint(shape.fill, fill)
    shape.line.fill.background()
    shape.shadow.inherit = False
    return shape


def label(slide, rect, text, size, color, font, *, centered=False, bold=False):
    box = slide.shapes.add_textbox(*(Inches(n) for n in rect))
    box.name = f"Prism text {box.shape_id}"
    frame = box.text_frame
    frame.word_wrap = True
    frame.auto_size = MSO_AUTO_SIZE.NONE
    frame.vertical_anchor = MSO_ANCHOR.MIDDLE
    frame.text = text
    for p in frame.paragraphs:
        p.alignment = PP_ALIGN.CENTER if centered else PP_ALIGN.LEFT
        p.font.name, p.font.size, p.font.bold = font, Pt(size), bold
        p.font.color.rgb = rgb(color)
    return box


def build(spec, theme):
    bg, ink, accent, panel, font, ornament = THEMES[theme]
    deck = Presentation()
    deck.slide_width, deck.slide_height = Inches(13 + 1 / 3), Inches(7.5)
    if not spec.get("slides"):
        raise ValueError("slides must contain at least one page")
    for index, item in enumerate(spec["slides"], 1):
        kind = item.get("kind", "content")
        if kind not in {"cover", "content", "flow", "timeline", "compare", "image"}:
            raise ValueError(f"Unsupported layout: {kind}")
        slide = deck.slides.add_slide(deck.slide_layouts[5])
        paint(slide.background.fill, bg)
        cover = kind == "cover"
        title = slide.shapes.title
        title.left, title.top = Inches(0.7), Inches(2 if cover else 0.38)
        title.width, title.height = Inches(11.9), Inches(2 if cover else 1.05)
        title.text = item["title"]
        title.text_frame.word_wrap = True
        title.text_frame.auto_size = MSO_AUTO_SIZE.NONE
        title.text_frame.vertical_anchor = MSO_ANCHOR.MIDDLE
        for p in title.text_frame.paragraphs:
            p.alignment = PP_ALIGN.LEFT
            p.font.name, p.font.size, p.font.bold = font, Pt(42 if cover else 30), True
            p.font.color.rgb = rgb(ink)
        slide.notes_slide.notes_text_frame.text = item.get("notes", "")
        items = item.get("items", [])
        if cover:
            rect = {
                "rule": (0.8, 1.7, 1.4, 0.08),
                "rail": (0, 0, 0.22, 7.5),
                "band": (0, 7, 13.33, 0.5),
            }
            block(slide, rect[ornament], accent)
            label(
                slide,
                (0.7, 4.1, 11.7, 1.35),
                item.get("subtitle", ""),
                23,
                accent,
                font,
            )
            continue
        label(
            slide,
            (11.7, 6.85, 0.9, 0.45),
            f"{index:02}",
            14,
            accent,
            font,
            centered=True,
        )
        if not 1 <= len(items) <= 5:
            raise ValueError(
                f"Page {index} requires 1–5 items. Split dense pages before building."
            )
        if kind in {"flow", "timeline", "compare"}:
            step = 12 / len(items)
            if kind == "timeline":
                block(slide, (0.7, 3.34, 12, 0.04), accent)
            for i, text in enumerate(items):
                x = 0.7 + step * i
                if kind == "timeline":
                    block(
                        slide,
                        (x + step / 2 - 0.12, 3.24, 0.24, 0.24),
                        accent,
                        MSO_SHAPE.OVAL,
                    )
                    label(
                        slide, (x, 3.8, step, 2.4), text, 19, ink, font, centered=True
                    )
                else:
                    shape = (
                        MSO_SHAPE.CHEVRON
                        if kind == "flow"
                        else MSO_SHAPE.ROUNDED_RECTANGLE
                    )
                    block(slide, (x, 2.1, step - 0.1, 3.7), panel, shape)
                    pad = 0.22 * step if kind == "flow" else 0.15
                    label(
                        slide,
                        (x + pad, 2.35, step - 2 * pad - 0.1, 3.2),
                        text,
                        19,
                        ink,
                        font,
                        centered=True,
                    )
        else:
            width = 11 if kind == "content" else 5.15
            if kind == "image":
                pic = slide.shapes.add_picture(
                    str(item["image"]), Inches(7), Inches(1.7), width=Inches(5.6)
                )
                if pic.height > Inches(4.95):
                    pic.width = int(pic.width * Inches(4.95) / pic.height)
                    pic.height = Inches(4.95)
                pic.left = Inches(9.8) - pic.width // 2
                pic.top = Inches(4.175) - pic.height // 2
            step = 5 / len(items)
            for i, text in enumerate(items):
                y = 1.6 + i * step
                label(
                    slide,
                    (0.65, y, 0.7, step),
                    f"{i + 1:02}",
                    16,
                    accent,
                    font,
                    bold=True,
                )
                label(slide, (1.45, y, width, step), text, 21, ink, font)
    return deck


def editable_text(slide):
    return [
        s
        for s in slide.shapes
        if s.has_text_frame
        and s.text.strip()
        and not s.rotation
        and (s.is_placeholder or s.shape_type == MSO_SHAPE_TYPE.TEXT_BOX)
        and None not in (s.left, s.top, s.width, s.height)
    ]


def restyle(slide, theme):
    _, ink, accent, _, font, _ = THEMES[theme]
    # Preserve picture/gradient backgrounds and custom branding on complex slides.
    if not slide.follow_master_background and slide.background.fill.type not in (
        MSO_FILL.SOLID,
        MSO_FILL.BACKGROUND,
        None,
    ):
        return False
    if any(
        s.shape_type == MSO_SHAPE_TYPE.PICTURE and s.left <= 0 and s.top <= 0
        for s in slide.shapes
    ):
        return False
    paint(slide.background.fill, THEMES[theme][0])
    for shape in editable_text(slide):
        title = shape == slide.shapes.title
        transparent = shape.fill.type in (None, MSO_FILL.BACKGROUND)
        for p in shape.text_frame.paragraphs:
            for run in p.runs:
                run.font.name = font
                if title:
                    run.font.bold = True
                if transparent and not run.hyperlink.address:
                    run.font.color.rgb = rgb(accent if title else ink)
    return True


def repair(deck, slide):
    fixes = []
    boxes = sorted(editable_text(slide), key=lambda s: s.top)
    for s in boxes:
        before = s.left, s.top, s.width, s.height
        width = min(s.width, deck.slide_width)
        height = min(s.height, deck.slide_height)
        left = min(max(0, s.left), deck.slide_width - width)
        top = min(max(0, s.top), deck.slide_height - height)
        if before != (left, top, width, height):
            s.left, s.top, s.width, s.height = left, top, width, height
            fixes.append(f"bounds:{s.shape_id}")
    # Move only small collisions in a single column, never reorder text.
    for upper, lower in zip(boxes, boxes[1:], strict=False):
        overlap = upper.top + upper.height - lower.top
        shift = overlap + Pt(4)
        if (
            abs(upper.left - lower.left) < Pt(8)
            and 0 < overlap < Pt(18)
            and lower.top + lower.height + shift <= deck.slide_height
        ):
            lower.left, lower.top = lower.left, lower.top + shift
            fixes.append(f"spacing:{lower.shape_id}")
    return fixes


def render(path, work):
    if pdfium is None:
        raise OSError("Preview requires pypdfium2")
    office = shutil.which("soffice") or shutil.which("libreoffice")
    if not office:
        raise OSError("LibreOffice unavailable")
    subprocess.run(
        [
            office,
            f"-env:UserInstallation={(work / 'profile').as_uri()}",
            "--headless",
            "--convert-to",
            "pdf",
            "--outdir",
            str(work),
            str(path.resolve()),
        ],
        check=True,
        timeout=150,
        capture_output=True,
    )
    return pdfium.PdfDocument(work / (path.stem + ".pdf"))


def scan(page, slide, preview):
    issues = []
    scale = min(1.25, 2400 / max(page.get_size()))
    bitmap = page.render(scale=scale)
    image = bitmap.to_pil().convert("RGB")
    bitmap.close()
    if preview:
        image.save(preview)
    if max(high - low for low, high in image.getextrema()) < 12:
        issues.append("blank_or_low_contrast")
    text = page.get_textpage()
    height = page.get_height()
    for box in editable_text(slide):
        # PDF coordinates start at bottom left. Check each box, so repeated
        # words elsewhere on the slide cannot mask a clipped line.
        left, top = box.left.pt, height - box.top.pt
        right, bottom = left + box.width.pt, top - box.height.pt
        visible = "".join(
            text.get_text_bounded(left - 1, bottom - 1, right + 1, top + 1).split()
        )
        expected = "".join(box.text.split())
        if expected and expected not in visible:
            issues.append(f"check_text:{box.shape_id}")
        bounds = (
            max(0, int(left * scale)),
            max(0, int((height - top) * scale)),
            min(image.width, int(right * scale)),
            min(image.height, int((height - bottom) * scale)),
        )
        if bounds[0] >= bounds[2] or bounds[1] >= bounds[3]:
            issues.append(f"off_page:{box.shape_id}")
            continue
        region = image.crop(bounds)
        if (
            region.width
            and region.height
            and max(hi - lo for lo, hi in region.getextrema()) < 20
        ):
            issues.append(f"low_contrast:{box.shape_id}")
    text.close()
    return issues


def process(deck, output, *, theme=None, preview=None, selected=None):
    if selected is not None and not selected <= set(range(1, len(deck.slides) + 1)):
        raise ValueError("Invalid slide selection")
    rows = []
    for i, slide in enumerate(deck.slides, 1):
        row = {"page": i, "fixes": [], "issues": []}
        if selected is None or i in selected:
            if theme and not restyle(slide, theme):
                row["issues"].append("custom_background")
            row["fixes"] = repair(deck, slide)
        rows.append(row)
    output.parent.mkdir(parents=True, exist_ok=True)
    deck.save(output)
    Presentation(output)
    if preview:
        preview.mkdir(parents=True, exist_ok=False)
        for attempt in range(2):
            changed = False
            with tempfile.TemporaryDirectory() as tmp:
                pdf = render(output, Path(tmp))
                try:
                    if len(pdf) != len(rows):
                        raise ValueError("Rendered page count differs from deck")
                    for i, slide in enumerate(deck.slides, 1):
                        page = pdf[i - 1]
                        issues = scan(page, slide, preview / f"page-{i:03}.png")
                        page.close()
                        row = rows[i - 1]
                        row["visual"] = issues
                        if attempt or (selected is not None and i not in selected):
                            continue
                        for box in editable_text(slide):
                            if f"check_text:{box.shape_id}" in issues:
                                box.text_frame.word_wrap = True
                                box.text_frame.auto_size = (
                                    MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
                                )
                                row["fixes"].append(f"autofit:{box.shape_id}")
                                changed = True
                finally:
                    pdf.close()
            if not changed:
                break
            deck.save(output)
            Presentation(output)
    return rows


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--theme", choices=THEMES)
    parser.add_argument("--preview", type=Path)
    parser.add_argument("--pages", type=int, nargs="+")
    args = parser.parse_args()
    if args.output.exists() or args.output.suffix.lower() != ".pptx":
        parser.error("Choose a new .pptx output path")
    new = args.source.suffix.lower() == ".json"
    if new:
        deck = build(
            json.loads(args.source.read_text(encoding="utf-8")),
            args.theme or "business",
        )
    else:
        deck = Presentation(args.source)
    rows = process(
        deck,
        args.output,
        theme=None if new else args.theme,
        preview=args.preview,
        selected=set(args.pages) if args.pages else None,
    )
    print(json.dumps(rows, ensure_ascii=False))


if __name__ == "__main__":
    main()

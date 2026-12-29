"""Semantic layouts for newly generated slides. All coordinates are canvas fractions."""

import math
import re
import unicodedata

from pptx.dml.color import RGBColor
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.util import Pt

from app.services.tooling.office.deck_catalog import THEMES

DESIGNS = {
    "cover": "title and short introduction",
    "comparison": "two peer groups",
    "example": "input and result",
    "steps": "ordered actions",
    "columns": "two or three parallel ideas",
    "rows": "labels and explanations",
    "focus": "main finding and supporting details",
    "timeline": "milestones with dates",
}

BLOCKS = {
    "type": "array",
    "minItems": 1,
    "maxItems": 6,
    "items": {
        "type": "object",
        "additionalProperties": False,
        "required": ["body"],
        "properties": {
            "heading": {"type": "string", "maxLength": 60},
            "body": {"type": "string", "minLength": 1, "maxLength": 500},
        },
    },
}


def choose_design(title, index, total, count=0):
    if index == 0 and total > 1:
        return "cover"
    for pattern, design in (
        (r"对比|比较|区别|边界|安全|对照|compare|versus|security", "comparison"),
        (r"案例|示例|纪要|周报|example|case study", "example"),
        (r"时间线|里程碑|历程|timeline|milestone", "timeline"),
        (r"行动|步骤|流程|实施|计划|steps|process|actions", "steps"),
        (r"痛点|问题|挑战|challenges", "columns"),
    ):
        if re.search(pattern, title, re.I):
            return design
    if count == 1:
        return "focus"
    return "columns" if count in (2, 3) else "rows"


def _units(text):
    return sum(1 if unicodedata.east_asian_width(ch) in "WF" else 0.55 for ch in text)


def _sections(spec):
    if spec.get("blocks"):
        return [(b.get("heading", "").strip(), b["body"].strip()) for b in spec["blocks"]]
    lines = [line.strip() for line in spec["text"].splitlines() if line.strip()]
    if len(lines) == 1 and _units(lines[0]) > 45:
        lines = re.split(r"(?<=[。！？])\s*|(?<=[.!?])\s+", lines[0])
    parts = []
    for line in filter(None, lines):
        label = re.match(r"^([^：:\n]{1,16})(?:：|:\s+)(.*)$", line)
        if label:
            parts.append(label.groups())
        elif parts and not parts[-1][1]:
            parts[-1] = (parts[-1][0], line)
        else:
            parts.append(("", line))
    return parts


def _extract(text, budget):
    if _units(text) <= budget:
        return text
    # Keep whole clauses only. Preserve qualifiers, quantities and the full source in notes.
    for stop in reversed(list(re.finditer(r"[。！？；]|[.!?;](?=\s)", text))):
        if _units(text[: stop.end()]) <= budget:
            return text[: stop.end()]
    return text


def prepare_slide(spec, index, total):
    parts = _sections(spec)
    design = spec.get("design", "auto")
    if design == "auto":
        design = choose_design(spec["title"], index, total, len(parts))
    notes = spec.get("notes", "")
    limit = {"cover": 1, "columns": 3, "focus": 3, "steps": 5, "timeline": 5}.get(design, 6)
    compact = spec.get("condense", True)
    shown = parts
    if compact:
        shown = [(h, _extract(body, 28 if design == "cover" else 48)) for h, body in parts[:limit]]
    elif len(parts) > limit:
        design = "rows"
    if not compact and len(parts) > 6:
        shown = [("", spec["text"])]
        design = "focus"
    if shown != parts:
        original = (
            "\n".join(f"{h}  {body}" if h else body for h, body in parts) if spec.get("blocks") else spec["text"]
        )
        notes = "\n\n".join(filter(None, [notes, original]))
    return design, shown, notes


def compose(deck, slide, spec, index, total, theme):
    design, parts, notes = prepare_slide(spec, index, total)
    bg, ink, accent = [RGBColor.from_string(s) for s in THEMES[theme].split()]
    cover = design == "cover"
    if cover:
        bg, ink = ink, bg
        accent = ink
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = bg
    body = slide.placeholders[1]._element
    body.getparent().remove(body)
    scale = min(deck.slide_width / Pt(960), deck.slide_height / Pt(540))

    def write(text, box, size, color, *, bold=False, role="Body", title=False):
        if not text:
            return
        x, y, w, h = box
        bounds = tuple(round(v * d) for v, d in zip(box, (deck.slide_width, deck.slide_height) * 2, strict=True))
        shape = slide.shapes.title if title else slide.shapes.add_textbox(*bounds)
        shape.left, shape.top, shape.width, shape.height = bounds
        shape.name = role
        frame = shape.text_frame
        frame.clear()
        frame.margin_top = frame.margin_bottom = frame.margin_left = frame.margin_right = 0
        frame.word_wrap = True
        frame.vertical_anchor = MSO_ANCHOR.MIDDLE
        frame.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
        font = size * scale
        widths = [_units(line) for line in text.splitlines()]
        while font > 15 * scale:
            capacity = max(1, w * deck.slide_width / Pt(font) * 0.94)
            lines = sum(max(1, math.ceil(u / capacity)) for u in widths)
            if lines * font * 1.42 <= h * deck.slide_height / Pt(1):
                break
            font -= 0.5
        frame.text = text
        for p in frame.paragraphs:
            p.alignment = PP_ALIGN.LEFT
            p.space_before = p.space_after = Pt(0)
            p.line_spacing = 1.08
            p.font.name = "Microsoft YaHei"
            p.font.size = Pt(max(1, round(font * 2) / 2))
            p.font.bold = bold
            p.font.color.rgb = color

    def joined(items):
        return "\n".join("  ".join(filter(None, item)) for item in items)

    title_box = (0.075, 0.20, 0.85, 0.30) if cover else (0.065, 0.055, 0.87, 0.16)
    write(spec["title"], title_box, 48 if cover else 34, accent, bold=True, role="Title", title=True)
    n = len(parts)
    if not n:
        return notes
    if cover:
        write(joined(parts), (0.08, 0.55, 0.82, 0.28), 23, ink, role="Subtitle")
    elif design == "focus" or n == 1:
        write(joined(parts[:1]), (0.07, 0.28, 0.85, 0.32), 32, ink, bold=True, role="Key point")
        write(joined(parts[1:]), (0.07, 0.65, 0.85, 0.25), 20, accent)
    elif design in ("comparison", "example", "columns"):
        if design == "columns":
            groups = [[item] for item in parts]
        else:
            cut = (n + 1) // 2
            groups = [parts[:cut], parts[cut:]]
        gap = 0.05
        width = (0.87 - gap * (len(groups) - 1)) / len(groups)
        for j, group in enumerate(groups):
            x = 0.065 + j * (width + gap)
            heading, body = group[0]
            label = heading or (f"{j + 1:02}" if design == "columns" else "")
            if design == "example" and j == 0:
                write(label, (x, 0.27, width, 0.11), 21, accent, bold=True, role="Panel heading")
                write(
                    "\n".join(filter(None, [body, joined(group[1:])])), (x, 0.40, width, 0.48), 23, ink, bold=True
                )
            else:
                write(label, (x, 0.28, width, 0.15), 26, accent, bold=True, role="Panel heading")
                write("\n".join(filter(None, [body, joined(group[1:])])), (x, 0.44, width, 0.44), 21, ink)
    else:
        pitch = 0.65 / n
        for j, (heading, body) in enumerate(parts):
            y = 0.26 + j * pitch
            if design == "steps":
                write(f"{j + 1:02}", (0.065, y, 0.105, pitch * 0.92), 32, accent, bold=True, role="Step")
                write(joined([(heading, body)]), (0.19, y, 0.745, pitch * 0.92), 23, ink)
            else:
                label = heading or f"{j + 1:02}"
                width = 0.22 if design == "timeline" else 0.26
                write(label, (0.065, y, width, pitch * 0.94), 21, accent, bold=True, role="Panel heading")
                write(body, (0.10 + width, y, 0.835 - width, pitch * 0.94), 20, ink)
    return notes

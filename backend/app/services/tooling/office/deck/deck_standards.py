"""Slide-wide typography and layout rules. Lengths are PowerPoint points unless normalized."""

import os
import re
from dataclasses import asdict, dataclass, replace
from functools import lru_cache
from pathlib import Path

from PIL import ImageFont
from pptx.enum.text import MSO_AUTO_SIZE
from pptx.util import Pt


@dataclass(frozen=True)
class Rules:
    font: str = "Microsoft YaHei"
    title_pt: int = 32
    cover_pt: int = 44
    body_pt: int = 21
    chart_pt: int = 16
    margin: float = 0.055
    gap: float = 0.024
    page_numbers: bool = False

    def grid(self, count, columns, top=0.23, bottom=0.92):
        rows = (count + columns - 1) // columns
        w = (1 - 2 * self.margin - (columns - 1) * self.gap) / columns
        h = (bottom - top - (rows - 1) * self.gap) / rows
        return [
            (self.margin + (i % columns) * (w + self.gap), top + (i // columns) * (h + self.gap), w, h)
            for i in range(count)
        ]


RANGES = {
    "cover_pt": (36, 48),
    "title_pt": (28, 36),
    "body_pt": (18, 24),
    "chart_pt": (14, 18),
    "margin": (0.04, 0.06),
    "gap": (0.01, 0.04),
}
STANDARD_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        **{
            key: {"type": "integer" if key.endswith("_pt") else "number", "minimum": low, "maximum": high}
            for key, (low, high) in RANGES.items()
        },
        "page_numbers": {"type": "boolean"},
    },
}


def rules(args):
    prefs = args.get("brand", {})
    direction = args.get("visual_plan", {}).get("direction", {})
    base = Rules(font=prefs.get("font", "Microsoft YaHei"), body_pt=max(18, min(24, direction.get("body_pt", 21))))
    return replace(base, **args.get("standards", {}))


@lru_cache(maxsize=1)
def installed():
    # Only inspect OS font directories. Model-provided font names never become filesystem paths.
    lookup = {}
    roots = [
        Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts",
        Path("/usr/share/fonts"),
        Path("/System/Library/Fonts"),
    ]
    for root in roots:
        if not root.is_dir():
            continue
        for path in sorted(root.rglob("*")):
            if path.suffix.lower() not in {".ttf", ".ttc", ".otf"}:
                continue
            try:
                family, style = ImageFont.truetype(str(path), 16).getname()
            except (OSError, ValueError):
                continue
            if style.lower() in {"regular", "normal", "book", "bold", "roman"}:
                lookup[(family.casefold(), style.lower() == "bold")] = path
    return lookup


@lru_cache(maxsize=32)
def face(family, bold):
    fonts = installed()
    for name in (family, "Microsoft YaHei", "Noto Sans CJK SC", "DejaVu Sans", "Arial"):
        path = fonts.get((name.casefold(), bold)) or fonts.get((name.casefold(), False))
        if path:
            try:
                return ImageFont.truetype(str(path), 100)
            except OSError:
                continue
    return ImageFont.load_default(size=100)


@lru_cache(maxsize=8192)
def width_em(token, font, bold=False):
    measured = face(font, bold).getlength(token) / 100
    if re.fullmatch(r"[\u3000-\u9fff]", token):
        return max(1, measured)
    return measured


def measure(text, font, size, width, bold=False):
    """Wrap words and CJK glyphs using FreeType advances and vertical font metrics."""
    lines = 0
    for line in text.split("\n"):
        used = 0
        lines += 1
        for token in re.findall(r"[A-Za-z0-9_]+|.", line):
            advance = width_em(token, font, bold) * size
            pieces = token if advance > width else (token,)
            for piece in pieces:
                length = width_em(piece, font, bold) * size
                if used and used + length > width:
                    lines += 1
                    used = 0
                used += length
    ascent, descent = face(font, bold).getmetrics()
    return lines * size * max(1.24, (ascent + descent) / 100) * 1.08


def fit(text, font, size, minimum, width, height, bold=False):
    low, high = int(minimum * 2), int(max(minimum, size) * 2)
    while low < high:
        mid = (low + high + 1) // 2
        if measure(text, font, mid / 2, width * 0.97, bold) <= height:
            low = mid
        else:
            high = mid - 1
    return low / 2


def apply(deck, slide, spec, args, index):
    if args.get("preserve_layout") or "layout" in spec or "template" in args:
        return
    style = rules(args)
    title = slide.shapes.title
    cover = spec.get("design") == "cover"
    if title is not None and not cover and spec.get("visual", {}).get("kind") != "image":
        title.left = round(deck.slide_width * style.margin)
        title.width = deck.slide_width - 2 * title.left
        title.top = round(deck.slide_height * 0.052)
        title.height = round(deck.slide_height * 0.14)
    for shape in slide.shapes:
        if not shape.has_text_frame or not shape.text.strip():
            continue
        is_title = title is not None and shape.shape_id == title.shape_id
        if not is_title and ("elements" in spec or "visual" in spec):
            continue
        tf = shape.text_frame
        if is_title:
            start = style.cover_pt if cover else style.title_pt
            floor = 36 if cover else 28
        else:
            old = tf.paragraphs[0].font.size
            if not old or old.pt < 16:
                continue
            start = style.body_pt if old.pt <= 22 else old.pt
            floor = 18
        width = (shape.width - tf.margin_left - tf.margin_right) / Pt(1)
        height = (shape.height - tf.margin_top - tf.margin_bottom) / Pt(1)
        size = fit(shape.text, style.font, start, floor, width, height, is_title)
        tf.word_wrap = True
        tf.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
        for para in tf.paragraphs:
            para.font.name = style.font
            para.font.size = Pt(size)
    if style.page_numbers and index:
        box = slide.shapes.add_textbox(
            round(deck.slide_width * 0.91),
            round(deck.slide_height * 0.945),
            round(deck.slide_width * 0.08),
            round(deck.slide_height * 0.045),
        )
        box.name = "Page number"
        box.text = str(index + 1)
        frame = box.text_frame
        frame.margin_top = frame.margin_bottom = frame.margin_left = frame.margin_right = 0
        p = frame.paragraphs[0]
        p.font.name = style.font
        p.font.size = Pt(11)
        from_color = title.text_frame.paragraphs[0].font.color if title else None
        if from_color and from_color.type == 1:
            p.font.color.rgb = from_color.rgb


def describe(args):
    style = rules(args)
    return {**asdict(style), "measured_font": face(style.font, False).getname()[0]}

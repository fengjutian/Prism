"""Measured, editable tables with repeated headers and content-aware row breaks."""

import math

from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE
from pptx.util import Pt

from app.services.tooling.office.deck import deck_design, deck_standards


def geometry(table, width, style):
    rows = [table["columns"], *table["rows"]]
    n = len(rows[0])
    if any(len(r) != n for r in rows):
        raise ValueError
    # A long cell may wrap, but may not crowd out all other columns.
    weights = [
        min(24, max(4, max(deck_standards.width_em(str(v), style.font) for v in col))) ** 0.75
        for col in zip(*rows, strict=True)
    ]
    widths = [width * (0.45 / n + 0.55 * w / sum(weights)) for w in weights]
    heights = []
    for r, row in enumerate(rows):
        lines = max(
            deck_standards.measure(str(v), style.font, style.chart_pt, max(1, w - 14), r == 0)
            for v, w in zip(row, widths, strict=True)
        )
        heights.append(max(34, math.ceil(lines + 12)))
    return widths, heights


def paginate(args):
    if not any("table" in slide for slide in args["slides"]):
        return args
    style = deck_standards.rules(args)
    width = args.get(
        "width_emu", {"4:3": 9144000, "16:10": 10972800}.get(args.get("aspect_ratio"), 12192000)
    ) / Pt(1)
    height = args.get("height_emu", 6858000) / Pt(1)
    slides = []
    for slide in args["slides"]:
        if "table" not in slide:
            slides.append(slide)
            continue
        table = slide["table"]
        _, heights = geometry(table, width * (1 - 2 * style.margin), style)
        cap = height * (0.54 if slide.get("text") else 0.69)
        groups = []
        start = 0
        used = heights[0]
        for i, h in enumerate(heights[1:]):
            if i > start and used + h > cap:
                groups.append((start, i))
                start = i
                used = heights[0]
            used += h
        groups.append((start, len(table["rows"])))
        if len(groups) > 1 and (args.get("auto_split") is False or args.get("preserve_layout")):
            groups = [(0, len(table["rows"]))]
        for i, (a, b) in enumerate(groups):
            part = {
                **table,
                "rows": table["rows"][a:b],
                "highlight_rows": [k - a for k in table.get("highlight_rows", []) if a < k <= b],
            }
            spec = {**slide, "table": part}
            if len(groups) > 1:
                spec["title"] = f"{slide['title']} ({i + 1}/{len(groups)})"
                if "seconds" in spec:
                    spec["seconds"] = slide["seconds"] // len(groups) + int(i < slide["seconds"] % len(groups))
            slides.append(spec)
    if len(slides) > 100:
        raise ValueError
    return {**args, "slides": slides}


def render(deck, slide, spec, args):
    table = spec["table"]
    style = deck_standards.rules(args)
    bg, ink, accent = deck_design.palette({"theme": args.get("theme", "business"), **args.get("brand", {})})
    caption = spec.get("text", "")
    ph = slide.placeholders[1]
    if caption:
        ph.text = caption
        for p in ph.text_frame.paragraphs:
            p.font.size = Pt(style.body_pt)
            p.font.color.rgb = ink
    else:
        ph._element.getparent().remove(ph._element)
    width = deck.slide_width / Pt(1) * (1 - 2 * style.margin)
    widths, heights = geometry(table, width, style)
    cap = deck.slide_height / Pt(1) * (0.54 if caption else 0.69)
    if sum(heights) > cap * style.chart_pt / 14 or min(widths) < 24:
        raise ValueError
    scale = min(1.35, cap / sum(heights))
    y = deck.slide_height * 0.22 + (cap - sum(heights) * scale) * Pt(1) * 0.22
    if caption:
        bottom = (y + Pt(sum(heights) * scale)) / deck.slide_height
        top = bottom + 0.03 if len(caption.splitlines()) > 2 else 0.79
        deck_design.locate(deck, ph, (style.margin, top, 1 - 2 * style.margin, 0.93 - top))
    rows = [table["columns"], *table["rows"]]
    shape = slide.shapes.add_table(
        len(rows), len(widths), round(deck.slide_width * style.margin), round(y), Pt(width), Pt(cap)
    )
    shape.name = "Data table"
    grid = shape.table
    for col, w in zip(grid.columns, widths, strict=True):
        col.width = Pt(w)
    for i, row in enumerate(rows):
        grid.rows[i].height = Pt(heights[i] * scale)
        for j, value in enumerate(row):
            cell = grid.cell(i, j)
            high = i in table.get("highlight_rows", [])
            cell.margin_left = cell.margin_right = Pt(5)
            cell.margin_top = cell.margin_bottom = Pt(2)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            cell.fill.solid()
            cell.fill.fore_color.rgb = ink if not i else accent if high else bg
            cell.text = str(value)
            cell.text_frame.word_wrap = True
            cell.text_frame.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
            for p in cell.text_frame.paragraphs:
                p.font.name = style.font
                p.font.size = Pt(style.chart_pt * min(1, scale))
                p.font.bold = not i or high
                p.font.color.rgb = bg if not i or high else ink

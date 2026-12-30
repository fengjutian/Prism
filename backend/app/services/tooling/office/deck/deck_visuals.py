"""Inline visual elements for the existing create_deck pipeline."""

import io
import re
from pathlib import Path

from PIL import Image, ImageOps
from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.util import Pt

from app.services.tooling.office.deck import deck_charts, deck_standards
from app.services.tooling.office.deck import deck_design as design
from app.services.tooling.office.deck.deck_catalog import choices, string

CHARTS = {
    **deck_charts.KINDS,
    "bar": XL_CHART_TYPE.BAR_CLUSTERED,
    "column": XL_CHART_TYPE.COLUMN_CLUSTERED,
    "line": XL_CHART_TYPE.LINE_MARKERS,
    "pie": XL_CHART_TYPE.PIE,
}
DIAGRAMS = ["flow", "architecture", "timeline", "fishbone", "pyramid", "matrix", "steps", "metrics"]
ICONS = {
    "next": MSO_SHAPE.CHEVRON,
    "document": MSO_SHAPE.FLOWCHART_DOCUMENT,
    "decision": MSO_SHAPE.FLOWCHART_DECISION,
    "idea": MSO_SHAPE.LIGHTNING_BOLT,
    "time": MSO_SHAPE.FLOWCHART_DELAY,
    "data": MSO_SHAPE.CAN,
    "star": MSO_SHAPE.STAR_5_POINT,
    "message": MSO_SHAPE.ROUNDED_RECTANGULAR_CALLOUT,
}


def _list(item, minimum, maximum):
    return {"type": "array", "items": item, "minItems": minimum, "maxItems": maximum}


def _object(required, **props):
    return {"type": "object", "properties": props, "additionalProperties": False, "required": required}


VISUAL = {
    "oneOf": [
        _object(["kind", "items"], kind=choices(*DIAGRAMS), items=_list(string(80), 2, 8)),
        _object(
            ["kind", "categories", "series"],
            kind=choices("auto", *(k for k in CHARTS if k not in ("scatter", "bubble"))),
            categories=_list(string(80), 2, 24),
            series=_list(
                _object(["name", "values"], name=string(60), values=_list({"type": "number"}, 2, 24)), 1, 5
            ),
        ),
        _object(
            ["kind", "items"],
            kind=choices("icons"),
            items=_list(_object(["icon", "label"], icon=choices(*ICONS), label=string(60)), 2, 4),
        ),
        *[
            _object(
                ["kind", field], kind=choices("image"), fit=choices("cover", "contain"), **{field: string(512)}
            )
            for field in ("picture", "picture_artifact_id", "asset")
        ],
        *[
            _object(
                ["kind", "categories", "series"],
                kind=choices(kind),
                categories=_list({"type": "number"}, 2, 100),
                series=_list(
                    _object(
                        ["name", "values", *extra],
                        name=string(60),
                        values=_list({"type": "number"}, 2, 100),
                        **extra,
                    ),
                    1,
                    5,
                ),
            )
            for kind, extra in (
                ("scatter", {}),
                ("bubble", {"sizes": _list({"type": "number", "exclusiveMinimum": 0}, 2, 100)}),
            )
        ],
        _object(
            ["kind", "layers"],
            kind=choices("architecture"),
            layers=_list(_list(string(48), 1, 5), 2, 5),
            links=_list(_object(["source", "target"], source=string(48), target=string(48)), 1, 36),
        ),
    ]
}


def finish_charts(slide, spec, args):
    if args.get("preserve_layout") or "template_page" in spec:
        return
    style = deck_standards.rules(args)
    visuals = [s["visual"] for s in [spec, *spec.get("elements", [])] if "categories" in s.get("visual", {})]
    for shape, visual in zip((s for s in slide.shapes if s.has_chart), visuals, strict=False):
        chart = shape.chart
        chart.font.name = style.font
        chart.font.size = Pt(style.chart_pt)
        categories = visual["categories"]
        if (
            len(chart.series) != 1
            or len(categories) > 10
            or visual["kind"] not in ("auto", "column", "bar", "line", "area", "pie", "doughnut")
        ):
            continue
        plot = chart.plots[0]
        plot.has_data_labels = True
        labels = plot.data_labels
        labels.font.size = Pt(style.chart_pt)
        unit = spec.get("unit", "").replace('"', "")
        fmt = (
            "#,##0" if all(float(x).is_integer() for x in chart.series[0].values if x is not None) else "#,##0.00"
        )
        labels.number_format = fmt + (f'"{unit}"' if unit else "")
        if spec.get("emphasis") in categories:
            _, ink, accent = design.palette({"theme": args.get("theme", "business"), **args.get("brand", {})})
            for category, point in zip(categories, chart.series[0].points, strict=True):
                point.format.fill.solid()
                point.format.fill.fore_color.rgb = accent if category == spec["emphasis"] else ink


def chart_kind(categories):
    if all(re.search(r"^(?:\d{4}(?:[-./年]|$)|Q[1-4]|\d{1,2}月|第.季度)", s, re.I) for s in categories):
        return "line"
    return "bar" if len(categories) > 6 or max(map(len, categories)) > 7 else "column"


def _chart(deck, slide, visual, theme, *, brand=None, box=(0.075, 0.25, 0.85, 0.65)):
    categories = visual["categories"]
    kind = visual["kind"]
    if kind == "auto":
        kind = chart_kind(categories)
    data = deck_charts.chart_data(kind, categories, visual["series"])
    chart = slide.shapes.add_chart(CHARTS[kind], *design.rect(deck, box), data).chart
    _, ink, accent = design.palette({"theme": theme, **(brand or {})})
    chart.font.color.rgb = ink
    chart.font.size = Pt(15)
    chart.font.name = "Microsoft YaHei"
    chart.has_legend = True
    chart.legend.position = XL_LEGEND_POSITION.BOTTOM
    chart.legend.include_in_layout = False
    deck_charts.render_chart(chart, kind, accent, ink)


def _picture(deck, slide, visual, read, spec, ink):
    key = visual["picture"]
    if Path(key).suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"}:
        raise ValueError
    with Image.open(io.BytesIO(read(key))) as source:
        if source.width * source.height > 24_000_000:
            raise ValueError
        image = ImageOps.exif_transpose(source).convert("RGBA")
    cover = spec.get("design") == "cover"
    design.locate(deck, slide.shapes.title, (0.055, 0.16 if cover else 0.07, 0.405, 0.30))
    frame = slide.shapes.title.text_frame
    for p in frame.paragraphs:
        p.font.size = Pt(36 if cover else 29)
    text = slide.shapes.add_textbox(
        *design.rect(deck, (0.055, 0.50 if cover else 0.39, 0.405, 0.36 if cover else 0.52))
    )
    text.text = spec["text"]
    frame = text.text_frame
    frame.word_wrap = True
    frame.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
    for p in frame.paragraphs:
        p.font.size = Pt(20)
        p.font.name = "Microsoft YaHei"
        p.font.color.rgb = ink
        p.space_after = Pt(8)
    x, y, w, h = design.rect(deck, (0.5, 0, 0.5, 1))
    cover_fit = visual.get("fit", "cover") == "cover"
    if not cover_fit:
        scale = min(w / image.width, h / image.height)
        iw, ih = max(1, round(scale * image.width)), max(1, round(scale * image.height))
        x, y, w, h = x + (w - iw) // 2, (h - ih) // 2, iw, ih
    stream = io.BytesIO()
    image.save(stream, format="PNG")
    pic = slide.shapes.add_picture(stream, x, y, w, h)
    if cover_fit:
        ratio = (image.width / image.height) / (w / h)
        if ratio > 1:
            pic.crop_left = pic.crop_right = (1 - 1 / ratio) / 2
        else:
            pic.crop_top = pic.crop_bottom = (1 - ratio) / 2


def visual_slide(deck, slide, spec, theme, read, brand=None):
    visual = spec["visual"]
    kind = visual["kind"]
    _, ink, accent = design.palette({"theme": theme})
    placeholder = slide.placeholders[1]._element
    placeholder.getparent().remove(placeholder)
    design.locate(deck, slide.shapes.title, (0.055, 0.04, 0.89, 0.15))
    for p in slide.shapes.title.text_frame.paragraphs:
        p.font.size = Pt(30)
        p.font.name = "Microsoft YaHei"
    if kind == "image":
        _picture(deck, slide, visual, read, spec, ink)
    elif kind in DIAGRAMS:
        design.diagram(deck, {**visual, "theme": theme}, slide=slide)
    elif kind == "icons":
        width = 0.9 / len(visual["items"])
        edge = round(min(deck.slide_height * 0.17, deck.slide_width * width * 0.5))
        for i, item in enumerate(visual["items"]):
            x = 0.05 + i * width
            icon = slide.shapes.add_shape(
                ICONS[item["icon"]],
                round((x + width / 2) * deck.slide_width - edge / 2),
                round(0.33 * deck.slide_height),
                edge,
                edge,
            )
            icon.fill.solid()
            icon.fill.fore_color.rgb = accent
            icon.line.fill.background()
            box = slide.shapes.add_textbox(*design.rect(deck, (x + 0.01, 0.56, width - 0.02, 0.27)))
            box.text = item["label"]
            box.text_frame.vertical_anchor = MSO_ANCHOR.MIDDLE
            box.text_frame.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
            box.text_frame.word_wrap = True
            for p in box.text_frame.paragraphs:
                p.font.size = Pt(21)
                p.font.color.rgb = ink
                p.alignment = PP_ALIGN.CENTER
    else:
        _chart(deck, slide, visual, theme, brand=brand)
    return "\n\n".join(filter(None, [spec.get("notes"), spec["text"] if kind != "image" else ""]))

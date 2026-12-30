"""Conservative copy editing, template style transfer, and native slide builds."""

import re
from copy import deepcopy

from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE_TYPE
from pptx.oxml.ns import qn

from app.services.tooling.office.deck import deck_design

_PREFIX = re.compile(
    r"^(?:综上所述|总而言之|众所周知|不难发现|值得一提的是|值得注意的是|毋庸置疑|"
    r"在当今快速发展的时代|在当今数字化时代|在当今信息爆炸的时代|"
    r"in conclusion|as we all know|in today['’]s fast-paced world|it is worth noting that)"
    r"(?:[，,:：]\s*|\s+)(?=\S)",
    re.I,
)
_PHRASES = {
    "进行分析和研究": "分析研究",
    "进行深入分析": "深入分析",
    "进行全面分析": "全面分析",
    "进行优化和改进": "改进",
    "进行有效的沟通": "有效沟通",
    "进行了分析": "分析了",
    "在此基础之上": "在此基础上",
    "以便于": "以便",
    "in order to": "to",
    "at this point in time": "now",
}
_QUOTED = re.compile(r'“[^”]*”|「[^」]*」|"[^"]*"|\x60[^\x60]*\x60|https?://\S+')


def polish(text):
    out = []
    for raw in text.splitlines(keepends=True):
        if raw.startswith(("    ", "#", "@", "http", "=")) or _QUOTED.search(raw):
            out.append(raw)
            continue
        line = _PREFIX.sub("", raw)
        for old, new in _PHRASES.items():
            line = re.sub(r"\b" + old + r"\b", new, line) if old.isascii() else line.replace(old, new)
        out.append(line if line.strip() else raw)
    return "".join(out)


def edit_copy(args):
    if args.get("preserve_layout") or not args.get("polish", True):
        return args
    result = deepcopy(args)
    changed = []
    for n, spec in enumerate(result["slides"], 1):
        if spec.get("polish") is False or any(key in spec for key in ("visual", "layout", "elements")):
            continue
        original = deepcopy(spec)
        spec["title"] = polish(spec["title"])
        spec["text"] = polish(spec["text"])
        for block in spec.get("blocks", []):
            for key in ("heading", "body"):
                if key in block:
                    block[key] = polish(block[key])
        if original != spec:
            changed.append(n)
    result["polished_pages"] = changed
    return result


def deck_theme(deck, template, args):
    # Transfer the canvas size before composition, so charts and images keep their aspect ratios.
    if not any(k in args for k in ("aspect_ratio", "width_emu", "height_emu")):
        deck.slide_width = template.slide_width
        deck.slide_height = template.slide_height
    profile = deck_design.extract(template)
    brand = {"palette": profile["palette"]}
    font = next((name for name in profile["fonts"] if name and not name.startswith("+") and len(name) <= 64), None)
    if font:
        brand["font"] = font
    return {**args, "brand": {**brand, **args.get("brand", {})}}


def template_boxes(slide, height):
    title = slide.shapes.title
    return [
        s
        for s in slide.shapes
        if s.has_text_frame
        and s != title
        and (s.text.strip() or (s.is_placeholder and s.placeholder_format.idx == 1))
        and s.top is not None
        and s.top < height * 0.93
    ]


def apply_template(deck, template, args):
    # Never clone source slide XML, hyperlinks, embedded workbooks, or notes.
    sx, sy = deck.slide_width / template.slide_width, deck.slide_height / template.slide_height
    logo = (
        deck_design.logo_bytes(template, args["template_logo_sha256"].lower())
        if args.get("template_logo_sha256")
        else None
    )
    samples = [template_boxes(slide, template.slide_height) for slide in template.slides]
    for index, (slide, spec) in enumerate(zip(deck.slides, args["slides"], strict=True)):
        new = template_boxes(slide, deck.slide_height)
        selected = spec.get("template_page")
        if selected is None:
            selected = (
                1
                if index == 0 or len(samples) == 1
                else min(
                    range(2, len(samples) + 1),
                    key=lambda n: (abs(len(samples[n - 1]) - len(new)), abs(n - 1 - index)),
                )
            )
        if not 1 <= selected <= len(template.slides):
            raise ValueError
        source = template.slides[selected - 1]
        if source.background.fill.type == 1 and source.background.fill.fore_color.type == 1:
            slide.background.fill.solid()
            slide.background.fill.fore_color.rgb = source.background.fill.fore_color.rgb
        old_title = source.shapes.title
        new_title = slide.shapes.title
        old = samples[selected - 1]
        pairs = []
        if old_title is not None and new_title is not None:
            pairs.append((old_title, new_title))
        matched = len(old) == len(new) and not any(k in spec for k in ("visual", "elements", "layout"))
        if matched:
            pairs.extend(zip(old, new, strict=True))
        for src, dst in pairs:
            if matched and all(v is not None for v in (src.left, src.top, src.width, src.height)):
                dst.left, dst.top = round(src.left * sx), round(src.top * sy)
                dst.width, dst.height = round(src.width * sx), round(src.height * sy)
                if src.fill.type == 1 and src.fill.fore_color.type == 1:
                    dst.fill.solid()
                    dst.fill.fore_color.rgb = src.fill.fore_color.rgb
                for attr in ("margin_left", "margin_right", "margin_top", "margin_bottom", "vertical_anchor"):
                    value = getattr(src.text_frame, attr)
                    if value is not None:
                        setattr(dst.text_frame, attr, value)
            first = src.text_frame.paragraphs[0]
            fonts = [r.font for r in first.runs[:1]] + [first.font]
            for p in dst.text_frame.paragraphs:
                if first.alignment is not None:
                    p.alignment = first.alignment
                for target in [p.font, *(run.font for run in p.runs)]:
                    for attr in ("name", "size", "bold", "italic"):
                        value = next((getattr(f, attr) for f in fonts if getattr(f, attr) is not None), None)
                        if value is not None:
                            setattr(target, attr, value)
                    color = next((f.color.rgb for f in fonts if f.color.type == 1), None)
                    if color is not None:
                        target.color.rgb = RGBColor.from_string(str(color))
        if logo and not args["brand"].get("logo"):
            deck_design.brand_marks(deck, slide, {}, logo)


def animate_deck(deck, args):
    for slide, spec in zip(deck.slides, args["slides"], strict=True):
        transition = spec.get("transition", args.get("transition", "none"))
        build = spec.get("build", args.get("build", "none"))
        if transition != "none":
            deck_design.regenerate(deck, slide, {"transition": transition})
        if build == "none":
            continue
        boxes = [
            s
            for s in slide.shapes
            if s != slide.shapes.title
            and s.top is not None
            and s.top < deck.slide_height * 0.93
            and ((s.has_text_frame and s.text.strip()) or s.has_chart or s.shape_type == MSO_SHAPE_TYPE.PICTURE)
        ]
        if build == "auto":
            if spec.get("design") == "cover" or len(boxes) > 8:
                continue
            boxes = [
                s for s in boxes if s.name not in ("Step", "Panel heading", "Section heading", "Takeaway label")
            ]
        if boxes:
            old = slide._element.find(qn("p:timing"))
            if old is not None:
                slide._element.remove(old)
            deck_design._appear(slide, boxes)

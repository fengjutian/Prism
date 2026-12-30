"""Editable slide styling, native diagrams and images. No external resource fetching."""

from __future__ import annotations

import hashlib
import io
import math
from collections import Counter
from copy import deepcopy

from defusedxml import ElementTree
from PIL import Image, ImageOps
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.oxml.xmlchemy import OxmlElement
from pptx.util import Pt
from prism_tools.engines.deck import slide_design

from app.services.tooling.office.deck.deck_catalog import GRIDS, THEMES, VARIANTS


def _luminance(color):
    channels = [value / 255 for value in color]
    linear = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in channels]
    return sum(a * b for a, b in zip(linear, (0.2126, 0.7152, 0.0722), strict=True))


def palette(args):
    codes = args.get("palette") or THEMES[args.get("theme", "business")].split()
    colors = [RGBColor.from_string(c.upper()) for c in codes]
    if args.get("palette"):
        # Brand colors are sometimes supplied in logo order instead of background, ink, accent.
        bg, ink, accent = [_luminance(c) + 0.05 for c in colors]
        if max(bg, ink) / min(bg, ink) < 4.5 or max(bg, accent) / min(bg, accent) < 3:
            return [RGBColor.from_string(c) for c in THEMES["business"].split()]
    return colors


def rect(deck, box):
    return tuple(round(v * s) for v, s in zip(box, (deck.slide_width, deck.slide_height) * 2, strict=True))


def locate(deck, shape, box):
    shape.left, shape.top, shape.width, shape.height = rect(deck, box)


def position(deck, slide, layout):
    grid, variant = layout.split("-")
    dx, dy = VARIANTS[variant]
    title = slide.shapes.title
    others = [s for s in slide.shapes if s != title and s.has_text_frame and s.text.strip()]
    if not title or len(others) != 1 or len(slide.shapes) > 2:
        return False
    for shape, (x, y, w, h) in zip((title, others[0]), GRIDS[grid], strict=True):
        locate(deck, shape, (dx + x * (1 - 2 * dx), dy + y * (1 - 2 * dy), w * (1 - 2 * dx), h * (1 - 2 * dy)))
        shape.text_frame.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
        shape.text_frame.word_wrap = True
    return True


def style(slide, args, beautify=False):
    bg, ink, accent = palette(args)
    fill = slide.background.fill
    fill.solid()
    fill.fore_color.rgb = bg
    for shape in slide.shapes:
        if not shape.has_text_frame or not shape.text.strip() or shape.fill.type is not None:
            continue
        title = shape == slide.shapes.title
        for p in shape.text_frame.paragraphs:
            for font in [p.font, *(r.font for r in p.runs)]:
                font.color.rgb = accent if title else ink
                if args.get("font"):
                    font.name = args["font"]
                if beautify:
                    font.size = Pt(29 if title else 19)
                    font.bold = title
        if beautify:
            shape.text_frame.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
            shape.text_frame.word_wrap = True


def _rgb(color):
    return str(color.rgb) if color.type is not None and color.type == 1 else None


def extract(deck):
    colors, fonts, images, footers = [], [], [], []
    for master in deck.slide_masters:
        for rel in master.part.rels.values():
            if rel.reltype.endswith("/theme") and not rel.is_external:
                root = ElementTree.fromstring(rel.target_part.blob)
                for key in ("lt1", "dk1", "accent1"):
                    node = root.find(".//" + qn("a:clrScheme") + "/" + qn("a:" + key))
                    if node is not None and len(node):
                        colors.append(node[0].get("lastClr") or node[0].get("val"))
                fonts.extend(n.get("typeface") for n in root.iter(qn("a:latin")) if n.get("typeface"))
    ink, accent, background = [], [], []
    for group, slides in (("master", deck.slide_masters), ("layout", deck.slide_layouts), ("slide", deck.slides)):
        for n, slide in enumerate(slides, 1):
            if group == "slide" and slide.background.fill.type == 1:
                background.append(_rgb(slide.background.fill.fore_color))
            for s in slide.shapes:
                if slide_design.kind(s) == "picture" and len(images) < 24:
                    images.append(
                        {
                            "scope": group,
                            "page": n,
                            "shape": s.shape_id,
                            "sha256": hashlib.sha256(s.image.blob).hexdigest(),
                            "box": [s.left, s.top, s.width, s.height],
                        }
                    )
                if not s.has_text_frame:
                    continue
                if s.top and s.top > deck.slide_height * 0.88 and s.text.strip() and len(footers) < 12:
                    footers.append(s.text[:100])
                for p in s.text_frame.paragraphs:
                    for f in [p.font, *(r.font for r in p.runs)]:
                        if f.name:
                            fonts.append(f.name)
                        (accent if s == getattr(slide.shapes, "title", None) else ink).append(_rgb(f.color))

    def common(values, fallback):
        counts = Counter(v for v in values if v and len(v) == 6 and all(c in "0123456789ABCDEFabcdef" for c in v))
        return counts.most_common(1)[0][0] if counts else fallback

    fallback = (colors + THEMES["business"].split())[:3]
    return {
        "palette": [
            common(a, common([b], c))
            for a, b, c in zip((background, ink, accent), fallback, THEMES["business"].split(), strict=True)
        ],
        "fonts": [key for key, _ in Counter(fonts).most_common(12)],
        "masters": [s._element.cSld.get("name", "") for s in deck.slide_masters],
        "layouts": [s.name for s in deck.slide_layouts],
        "brand_image_candidates": images,
        "footers": footers,
    }


def logo_bytes(deck, digest):
    for slides in (deck.slide_masters, deck.slide_layouts, deck.slides):
        for slide in slides:
            for shape in slide.shapes:
                if (
                    slide_design.kind(shape) == "picture"
                    and hashlib.sha256(shape.image.blob).hexdigest() == digest
                ):
                    return shape.image.blob
    raise ValueError


def brand_marks(deck, slide, args, logo):
    if logo:
        with Image.open(io.BytesIO(logo)) as im:
            factor = min(0.11 * deck.slide_width / im.width, 0.045 * deck.slide_height / im.height)
            w, h = round(factor * im.width), round(factor * im.height)
        slide.shapes.add_picture(
            io.BytesIO(logo), round(0.98 * deck.slide_width) - w, round(0.01 * deck.slide_height), w, h
        )
    if "footer" in args:
        shape = slide.shapes.add_textbox(*rect(deck, (0.055, 0.945, 0.89, 0.045)))
        frame = shape.text_frame
        frame.margin_top = frame.margin_bottom = 0
        frame.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
        shape.text = args["footer"]
        p = frame.paragraphs[0]
        p.font.size = Pt(11)
        p.font.color.rgb = palette(args)[1]


def resize(deck, ratio):
    x, y = map(int, ratio.split(":"))
    height = 6858000 if x >= y else 12192000
    width = round(height * x / y)
    factor = min(width / deck.slide_width, height / deck.slide_height)
    dx, dy = (width - factor * deck.slide_width) / 2, (height - factor * deck.slide_height) / 2
    for slide in deck.slides:
        for s in slide.shapes:
            if None in (s.left, s.top, s.width, s.height):
                continue
            s.left, s.top = round(dx + factor * s.left), round(dy + factor * s.top)
            s.width, s.height = round(s.width * factor), round(s.height * factor)
            if s.has_text_frame:
                for p in s.text_frame.paragraphs:
                    for f in [p.font, *(r.font for r in p.runs)]:
                        if f.size:
                            f.size = max(Pt(1), round(f.size * factor))
                s.text_frame.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
    deck.slide_width, deck.slide_height = width, height


def new_slide(deck, args):
    layout = min(deck.slide_layouts, key=lambda layout: len(layout.placeholders))
    slide = deck.slides.add_slide(layout)
    bg, ink, _ = palette(args)
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = bg
    title = slide.shapes.add_textbox(*rect(deck, (0.055, 0.045, 0.89, 0.14)))
    title.text = args["title"]
    p = title.text_frame.paragraphs[0]
    p.font.size = Pt(28)
    p.font.bold = True
    p.font.color.rgb = ink
    p.font.name = args.get("font", "Microsoft YaHei")
    title.text_frame.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
    title.text_frame.word_wrap = True
    return slide


def architecture(deck, slide, args, bounds):
    layers = args["layers"]
    left, top, width, height = bounds
    bg, ink, accent = palette(args)
    nodes = {}
    if not 2 <= len(layers) <= 5:
        raise ValueError
    pitch = height / len(layers)
    for row, labels in enumerate(layers):
        if not 1 <= len(labels) <= 5:
            raise ValueError
        slot = width / len(labels)
        for col, label in enumerate(labels):
            if label in nodes or not label.strip():
                raise ValueError
            w = min(slot * 0.92, width * 0.76)
            box = (left + (col + 0.5) * slot - w / 2, top + (row + 0.12) * pitch, w, 0.64 * pitch)
            node = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, *rect(deck, box))
            nodes[label] = (row, node)
            node.fill.solid()
            node.fill.fore_color.rgb = accent if row == 0 else ink
            node.line.fill.background()
            node.text = label
            frame = node.text_frame
            frame.word_wrap = True
            frame.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
            frame.vertical_anchor = MSO_ANCHOR.MIDDLE
            frame.margin_left = frame.margin_right = Pt(4)
            for p in frame.paragraphs:
                p.font.name = args.get("font", "Microsoft YaHei")
                p.font.color.rgb = bg
                p.font.size = Pt(19 if len(labels) < 4 else 16)
                p.alignment = PP_ALIGN.CENTER
    links = args.get("links")
    if links is None:
        links = [
            {"source": s, "target": t}
            for upper, lower in zip(layers, layers[1:], strict=False)
            for s, t in (
                zip(upper, lower, strict=True)
                if len(upper) == len(lower)
                else ((s, t) for s in upper for t in lower)
            )
        ]
    seen = set()
    for link in links:
        key = link["source"], link["target"]
        if key in seen or any(k not in nodes for k in key):
            raise ValueError
        seen.add(key)
        (a, src), (b, dst) = (nodes[k] for k in key)
        if b != a + 1:
            raise ValueError
        edge = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, 0, 0, 1, 1)
        edge.begin_connect(src, 2)
        edge.end_connect(dst, 0)
        edge.line.color.rgb = accent
        edge.line.width = Pt(1.6)
        arrow = OxmlElement("a:tailEnd")
        arrow.set("type", "triangle")
        edge._element.spPr.get_or_add_ln().append(arrow)


def diagram(deck, args, *, slide=None, bounds=None):
    if slide is None:
        slide = new_slide(deck, args)
    bg, ink, accent = palette(args)
    if args["kind"] == "architecture" and "layers" in args:
        architecture(deck, slide, args, bounds or (0.055, 0.22, 0.89, 0.68))
        return
    items = args["items"]
    count = len(items)
    kind = args["kind"]

    def project(x, y):
        if bounds is None:
            return x, y
        left, top, width, height = bounds
        return left + x * width, top + (y - 0.2) * height / 0.74

    def line(x, y, u, v):
        s = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, *rect(deck, (*project(x, y), *project(u, v))))
        s.line.color.rgb = accent
        s.line.width = Pt(2)

    def node(box, text, shape=MSO_SHAPE.ROUNDED_RECTANGLE, primary=True):
        if bounds is not None:
            x, y, w, h = box
            box = (*project(x, y), w * bounds[2], h * bounds[3] / 0.74)
        s = slide.shapes.add_shape(shape, *rect(deck, box))
        s.fill.solid()
        s.fill.fore_color.rgb = accent if primary else ink
        s.line.fill.background()
        if shape == MSO_SHAPE.CHEVRON:
            s.adjustments[0] = 0.15
        s.text = text
        frame = s.text_frame
        frame.margin_top = frame.margin_bottom = Pt(1)
        frame.margin_left = frame.margin_right = Pt(3)
        frame.word_wrap = True
        frame.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
        frame.vertical_anchor = MSO_ANCHOR.MIDDLE
        for p in frame.paragraphs:
            p.alignment = PP_ALIGN.CENTER
            p.font.size = Pt(17)
            p.font.name = args.get("font", "Microsoft YaHei")
            p.font.color.rgb = bg

    if kind == "pyramid":
        for i, text in enumerate(items):
            w = 0.28 + 0.6 * i / (count - 1)
            node(((1 - w) / 2, 0.21 + i * 0.72 / count, w, 0.67 / count), text, MSO_SHAPE.TRAPEZOID, i % 2 == 0)
    elif kind == "architecture":
        line(0.5, 0.38, 0.5, 0.52)
        step = 0.9 / (count - 1)
        line(0.05 + step / 2, 0.52, 0.95 - step / 2, 0.52)
        node((0.25, 0.23, 0.50, 0.15), items[0])
        for i, text in enumerate(items[1:]):
            x = 0.05 + step * (i + 0.5)
            line(x, 0.52, x, 0.62)
            node((x - step * 0.45, 0.62, step * 0.90, 0.24), text, primary=False)
    elif kind in {"timeline", "fishbone"}:
        fish = kind == "fishbone"
        line(0.05, 0.57, 0.95, 0.57)
        if fish:
            node((0.79, 0.475, 0.18, 0.19), items[-1], MSO_SHAPE.CHEVRON)
            items = items[:-1]
        step = (0.70 if fish else 0.9) / math.ceil(len(items) / 2)
        for i, text in enumerate(items):
            x = 0.05 + step * (i // 2 + 0.5)
            top = i % 2 == 0
            anchor = x + (0.04 if fish else (i % 2 - 0.5) * step * 0.28)
            line(x, 0.43 if top else 0.71, anchor, 0.57)
            if not fish:
                node((anchor - 0.012, 0.55, 0.024, 0.04), "", MSO_SHAPE.OVAL)
            node((x - step * 0.45, 0.24 if top else 0.71, step * 0.90, 0.19), text, primary=top)
    else:
        columns = min(count, 2 if kind == "matrix" else 4)
        rows = math.ceil(count / columns)
        for i, text in enumerate(items):
            r, c = divmod(i, columns)
            w, h = 0.9 / columns, 0.70 / rows
            form = {
                "flow": MSO_SHAPE.CHEVRON,
                "steps": MSO_SHAPE.RIGHT_ARROW,
                "metrics": MSO_SHAPE.ROUNDED_RECTANGLE,
                "matrix": MSO_SHAPE.RECTANGLE,
            }[kind]
            height = min(h - 0.05, 0.23) if kind in {"flow", "steps"} else h - 0.05
            node(
                (0.05 + c * w + 0.006, 0.22 + r * h + (h - height) / 2, w - 0.012, height), text, form, i % 2 == 0
            )


def illustrate(deck, slide, body, fit):
    with Image.open(io.BytesIO(body)) as source:
        if source.width * source.height > 24_000_000:
            raise ValueError
        image = ImageOps.exif_transpose(source).convert("RGBA")
    x, y, w, h = rect(deck, (0.54, 0.25, 0.41, 0.65))
    for s in slide.shapes:
        if s == slide.shapes.title:
            if s.top + s.height > y:
                locate(deck, s, (0.05, 0.04, 0.90, 0.17))
        elif s.has_text_frame and s.text.strip() and len(slide.shapes) <= 2:
            locate(deck, s, (0.05, 0.26, 0.45, 0.63))
            s.text_frame.word_wrap = True
            s.text_frame.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
        elif s.left + s.width > x and s.top + s.height > y:
            raise ValueError
    if fit == "cover":
        image = ImageOps.fit(image, (1200, max(1, min(3600, round(1200 * h / w)))))
    else:
        scale = min(w / image.width, h / image.height)
        iw, ih = round(scale * image.width), round(scale * image.height)
        x, y = x + (w - iw) // 2, y + (h - ih) // 2
        w, h = iw, ih
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    slide.shapes.add_picture(io.BytesIO(buf.getvalue()), x, y, w, h)


def regenerate(deck, slide, args):
    title = slide.shapes.title
    boxes = [s for s in slide.shapes if s.has_text_frame and s != title and s.text.strip()]
    if changes := args.get("replacements"):
        if "text" in args:
            raise ValueError
        targets = {}
        for change in changes:
            matches = [box for box in boxes if box.text == change["original"]]
            if len(matches) != 1 or matches[0].shape_id in targets:
                raise ValueError
            box = matches[0]
            targets[box.shape_id] = (box, change["replacement"])
        for box, replacement in targets.values():
            frame = box.text_frame
            value = (box.text + "\n" if args.get("bilingual") else "") + replacement
            # Retain paragraph typography on editable multi-element layouts.
            style = frame.paragraphs[0]._p.find(qn("a:pPr"))
            frame.text = value
            if style is not None:
                for paragraph in frame.paragraphs:
                    current = paragraph._p.find(qn("a:pPr"))
                    if current is not None:
                        paragraph._p.remove(current)
                    paragraph._p.insert(0, deepcopy(style))
            frame.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
    for key in ("title", "text"):
        if key not in args:
            continue
        target = title if key == "title" else boxes[0] if len(boxes) == 1 else None
        if target is None:
            raise ValueError
        target.text = (target.text + "\n" if args.get("bilingual") else "") + args[key]
        target.text_frame.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
    if "notes" in args:
        slide.notes_slide.notes_text_frame.text = args["notes"]
    if "layout" in args and not position(deck, slide, args["layout"]):
        raise ValueError
    if any(k in args for k in ("theme", "palette", "font")):
        style(slide, args, True)
    if "transition" in args:
        old = slide._element.find(qn("p:transition"))
        if old is not None:
            slide._element.remove(old)
        if args["transition"] != "none":
            tr = OxmlElement("p:transition")
            tr.append(OxmlElement("p:" + args["transition"]))
            slide._element.insert_element_before(tr, "p:timing", "p:extLst")
    if "build" in args:
        timing = slide._element.find(qn("p:timing"))
        if timing is not None:
            slide._element.remove(timing)
        if args["build"] == "appear":
            _appear(slide, boxes)
    if "move_to" in args:
        if args["move_to"] > len(deck.slides):
            raise ValueError
        ids = deck.slides._sldIdLst
        node = ids[args["page"] - 1]
        ids.remove(node)
        ids.insert(args["move_to"] - 1, node)


def _appear(slide, boxes):
    if not boxes:
        raise ValueError

    def add(parent, tag, **attrs):
        element = OxmlElement("p:" + tag)
        element.attrib.update(attrs)
        parent.append(element)
        return element

    timing = OxmlElement("p:timing")
    root = add(
        add(add(timing, "tnLst"), "par"), "cTn", id="1", dur="indefinite", restart="never", nodeType="tmRoot"
    )
    seq = add(add(root, "childTnLst"), "seq", concurrent="1", nextAc="seek")
    main = add(seq, "cTn", id="2", dur="indefinite", nodeType="mainSeq")
    children = add(main, "childTnLst")
    for index, box in enumerate(boxes):
        ident = 3 + index * 3
        step = add(add(children, "par"), "cTn", id=str(ident), fill="hold")
        add(add(step, "stCondLst"), "cond", delay="indefinite")
        effect = add(
            add(add(step, "childTnLst"), "par"),
            "cTn",
            id=str(ident + 1),
            fill="hold",
            nodeType="clickEffect",
            presetClass="entr",
            presetID="1",
        )
        action = add(add(effect, "childTnLst"), "set")
        behavior = add(action, "cBhvr")
        add(behavior, "cTn", id=str(ident + 2), dur="1", fill="hold")
        add(add(behavior, "tgtEl"), "spTgt", spid=str(box.shape_id))
        add(add(behavior, "attrNameLst"), "attrName").text = "style.visibility"
        add(add(action, "to"), "strVal", val="visible")
    for key, event in (("prevCondLst", "onPrev"), ("nextCondLst", "onNext")):
        add(add(add(seq, key), "cond", evt=event, delay="0"), "tgtEl").append(OxmlElement("p:sldTgt"))
    slide._element.insert_element_before(timing, "p:extLst")

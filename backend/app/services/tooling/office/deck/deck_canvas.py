"""Native free-position elements and trusted offline Lucide artwork."""

import io
import json
import re
from functools import lru_cache
from pathlib import Path

import pymupdf
from PIL import Image, ImageOps
from pptx.dml.color import RGBColor
from pptx.enum.text import MSO_AUTO_SIZE
from pptx.util import Pt

from app.services.tooling.office.deck import deck_design as design
from app.services.tooling.office.deck import deck_visuals

ALIASES = {
    "文档": "file",
    "文件": "file",
    "邮件": "mail",
    "会议": "users",
    "数据": "database",
    "时钟": "clock",
    "安全": "shield",
    "图表": "chart",
    "团队": "users",
    "人员": "user",
    "办公": "briefcase",
    "搜索": "search",
    "图片": "image",
    "下载": "download",
    "电脑": "monitor",
    "智能": "brain",
    "日历": "calendar",
    "设置": "settings",
    "消息": "message",
    "云": "cloud",
    "锁": "lock",
    "箭头": "arrow",
}


@lru_cache(maxsize=1)
def icons():
    return json.loads(Path(__file__).with_name("lucide_icons.json").read_text(encoding="utf8"))


def lookup(args):
    query = args.get("query", "").strip().lower()
    token = ALIASES.get(query, query)
    names = sorted((k for k in icons() if token in k), key=lambda k: (k != token, not k.startswith(token), k))
    start = args.get("offset", 0)
    return {"total": len(names), "items": names[start : start + args.get("limit", 30)], "categories": ALIASES}


@lru_cache(maxsize=128)
def glyph(name, color):
    if name not in icons() or not re.fullmatch("[0-9a-fA-F]{6}", color):
        raise ValueError
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="256" height="256" viewBox="0 0 24 24" fill="none" '
        f'stroke="#{color}" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">'
        f"{icons()[name]}</svg>"
    )
    with pymupdf.open(stream=svg.encode(), filetype="svg") as doc:
        return doc[0].get_pixmap(alpha=True).tobytes("png")


def image_bytes(data):
    with Image.open(io.BytesIO(data)) as im:
        if im.format not in {"PNG", "JPEG", "WEBP"} or im.width * im.height > 24_000_000:
            raise ValueError
        img = ImageOps.exif_transpose(im).convert("RGBA")
        img.thumbnail((2048, 2048))
        buf = io.BytesIO()
        img.save(buf, "PNG")
        return buf.getvalue(), img.width / img.height


def _place(slide, bounds, data, ratio, cover=False):
    x, y, w, h = bounds
    if not cover:
        iw = min(w, round(h * ratio))
        ih = min(h, round(w / ratio))
        x, y, w, h = x + (w - iw) // 2, y + (h - ih) // 2, iw, ih
    pic = slide.shapes.add_picture(io.BytesIO(data), x, y, w, h)
    if cover:
        factor = ratio * h / w
        if factor > 1:
            pic.crop_left = pic.crop_right = (1 - 1 / factor) / 2
        else:
            pic.crop_top = pic.crop_bottom = (1 - factor) / 2


def canvas(deck, slide, spec, args, read):
    if "blocks" in spec or "visual" in spec:
        raise ValueError
    placeholder = slide.placeholders[1]._element
    placeholder.getparent().remove(placeholder)
    design.locate(deck, slide.shapes.title, (0.05, 0.06, 0.90, 0.13))
    _, ink, accent = design.palette({**args, **args.get("brand", {})})
    boxes = []
    for e in spec["elements"]:
        x, y, w, h = e["box"]
        if w < 0.02 or h < 0.02 or y < 0.2 or x + w > 1.000001 or y + h > 0.940001:
            raise ValueError
        if any(
            min(x + w, a + c) - max(x, a) > 1e-6 and min(y + h, b + d) - max(y, b) > 1e-6 for a, b, c, d in boxes
        ):
            raise ValueError
        boxes.append(e["box"])
        bounds = design.rect(deck, e["box"])
        if e["kind"] == "text":
            box = slide.shapes.add_textbox(*bounds)
            box.text = e["text"]
            frame = box.text_frame
            frame.word_wrap = True
            frame.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
            for p in frame.paragraphs:
                p.font.size = Pt(e.get("size", 20))
                p.font.bold = e.get("bold", False)
                p.font.name = "Microsoft YaHei"
                p.font.color.rgb = RGBColor.from_string(e.get("color", str(ink)).upper())
        elif e["kind"] == "icon":
            _place(slide, bounds, glyph(e["icon"], e.get("color", str(accent))), 1)
        else:
            v = e["visual"]
            if v["kind"] in deck_visuals.DIAGRAMS:
                design.diagram(deck, {**v, "theme": args.get("theme", "business")}, slide=slide, bounds=e["box"])
            elif v["kind"] == "image":
                _place(slide, bounds, *image_bytes(read(v["picture"])), v.get("fit") == "cover")
            else:
                deck_visuals._chart(
                    deck, slide, v, args.get("theme", "business"), box=e["box"], brand=args.get("brand")
                )
    return "\n\n".join(filter(None, [spec.get("notes"), spec["text"]]))


def apply_brand(deck, args, read):
    brand = args.get("brand", {})
    if not brand:
        return
    theme = args.get("theme", "business")
    old = design.palette({"theme": theme})
    palette = design.palette({"theme": theme, **brand})
    mapping = dict(zip(old, palette, strict=True))
    logo = image_bytes(read(brand["logo"]))[0] if brand.get("logo") else None
    for slide in deck.slides:
        for fill in [slide.background.fill, *[s.fill for s in slide.shapes if s.has_text_frame]]:
            if fill.type == 1 and fill.fore_color.type == 1:
                color = fill.fore_color.rgb
                fill.fore_color.rgb = mapping.get(color, color)
        for shape in slide.shapes:
            if not shape.has_text_frame:
                continue
            for p in shape.text_frame.paragraphs:
                for font in [p.font, *(r.font for r in p.runs)]:
                    if brand.get("font"):
                        font.name = brand["font"]
                    if font.color.type == 1:
                        color = font.color.rgb
                        font.color.rgb = mapping.get(color, color)
        design.brand_marks(deck, slide, {"theme": theme, **brand}, logo)

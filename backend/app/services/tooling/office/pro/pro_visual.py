import io
import json
import re
import threading
from functools import lru_cache

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps
from prism_tools.engines.local import local_office, local_visual
from prism_tools.engines.pro import pro_excel

from app.services.knowledge_base import ocr
from app.services.tooling.office.advanced import advanced_media
from app.services.tooling.office.local import local_zip


def _save(pic, fmt="PNG", **opts):
    buf = io.BytesIO()
    pic.save(buf, fmt, **opts)
    return buf.getvalue()


def image(op, a, data):
    if op == "exif":
        with Image.open(io.BytesIO(data[0]), formats=("JPEG", "PNG", "WEBP")) as source:
            exif = source.getexif()
            return {
                k: str(exif.get(tag, ""))[:160]
                for k, tag in {"make": 271, "model": 272, "orientation": 274, "date": 306, "software": 305}.items()
            }
    pics, _ = local_visual._pictures(data)
    p = pics[0]
    if op == "palette":
        colors = p.convert("RGB").quantize(colors=8).convert("RGB").getcolors()
        return {
            "colors": [
                {"rgb": "#{:02x}{:02x}{:02x}".format(*rgb), "count": n} for n, rgb in sorted(colors, reverse=True)
            ]
        }
    if op == "batch_resize":
        files = {}
        for i, pic in enumerate(pics, 1):
            pic.thumbnail((a["width"], a["height"]))
            files[f"{i}.png"] = _save(pic)
        return "zip", local_zip._pack(files)[0][1]
    if op == "print_sheet":
        sheet = Image.new("RGB", (1240, 1754), "white")
        n = a["column"]
        w, h = 1200 // n, 1700 // ((len(pics) + n - 1) // n)
        for i, pic in enumerate(pics):
            pic.thumbnail((w - 12, h - 12))
            sheet.paste(pic, (20 + i % n * w + (w - pic.width) // 2, 27 + i // n * h + (h - pic.height) // 2), pic)
        return "pdf", _save(sheet, "PDF", resolution=150)
    if op == "icon":
        return "ico", _save(ImageOps.pad(p, (256, 256), color=(0, 0, 0, 0)), "ICO")
    if op == "trim":
        bg = Image.new("RGBA", p.size, p.getpixel((0, 0)))
        box = ImageChops.difference(p, bg).getbbox(alpha_only=False)
        if box:
            p = p.crop(box)
    elif op == "pad":
        w, h = a["width"], a["height"]
        if w < p.width or h < p.height:
            raise ValueError
        canvas = Image.new("RGBA", (w, h), a["color"])
        canvas.alpha_composite(p, ((w - p.width) // 2, (h - p.height) // 2))
        p = canvas
    elif op == "difference":
        if p.size != pics[1].size:
            raise ValueError
        diff = ImageChops.difference(p, pics[1])
        p = ImageChops.lighter(diff.convert("RGB"), diff.getchannel("A").convert("RGB"))
    elif op == "pixelate":
        x, y, w, h = (a[k] for k in ("x", "y", "width", "height"))
        if x + w > p.width or y + h > p.height:
            raise ValueError
        region = p.crop((x, y, x + w, y + h))
        p.paste(region.resize((max(1, w // 12), max(1, h // 12))).resize((w, h), Image.Resampling.NEAREST), (x, y))
    elif op == "remove_background":
        diff = ImageChops.difference(p.convert("RGB"), Image.new("RGB", p.size, a["color"]))
        r, g, b = diff.split()
        mask = ImageChops.lighter(ImageChops.lighter(r, g), b).point(lambda v: 255 if v > a["tolerance"] else 0)
        p.putalpha(ImageChops.darker(mask, p.getchannel("A")))
    elif op == "grayscale":
        alpha = p.getchannel("A")
        p = ImageOps.grayscale(p)
        p.putalpha(alpha)
    elif op == "blur":
        p = p.filter(ImageFilter.GaussianBlur(a["radius"]))
    elif op == "sharpen":
        p = p.filter(ImageFilter.SHARPEN)
    return "png", _save(p)


_lock = threading.Lock()


@lru_cache(maxsize=1)
def _provider():
    return ocr.get_ocr_provider()


def blocks(pic):
    if not isinstance(ocr.get_ocr_provider(), ocr.LocalOcrProvider):
        raise ValueError
    with _lock:
        engine = _provider()._get_engine()
        result = engine(_save(pic.convert("RGB")))
        if result.txts is None:
            return []
        if len(result.txts) > 1000:
            raise ValueError
        rows = []
        for box, text, score in zip(result.boxes, result.txts, result.scores, strict=True):
            xs, ys = zip(*box, strict=True)
            rows.append(
                {
                    "text": str(text)[:500],
                    "score": float(score),
                    "bounds": [int(min(xs)), int(min(ys)), int(max(xs)), int(max(ys))],
                }
            )
        return rows


def _lines(rows):
    lines = []
    for b in sorted(rows, key=lambda r: r["bounds"][1]):
        if not lines or b["bounds"][1] >= lines[-1][0]["bounds"][3]:
            lines.append([])
        lines[-1].append(b)
    return [[b["text"] for b in sorted(line, key=lambda r: r["bounds"][0])] for line in lines]


def recognize(op, a, data):
    pics, _ = local_visual._pictures(data)
    rows = blocks(pics[0])
    lines = _lines(rows)
    text = "\n".join(" ".join(line) for line in lines)
    if op == "batch":
        texts = [text, *["\n".join(r["text"] for r in blocks(pic)) for pic in pics[1:]]]
        return "txt", "\n\n".join(f"## {i}\n{v}" for i, v in enumerate(texts, 1)).encode()
    if op == "table":
        return local_office._save(pro_excel._write(lines), "xlsx")
    if op == "markdown":
        return "md", text.replace("\n", "  \n").encode()
    if op == "overlay":
        draw = ImageDraw.Draw(pics[0])
        for row in rows:
            draw.rectangle(row["bounds"], outline="#007dcc", width=2)
        return "png", _save(pics[0])
    if op == "json":
        return "json", json.dumps(rows, ensure_ascii=False).encode()
    if op == "contact":
        return {
            "emails": re.findall(r"[\w.+-]{1,64}@[\w.-]{1,128}\.\w{2,16}", text)[:30],
            "phones": re.findall(r"\+?\d[\d ()-]{5,20}\d", text)[:30],
        }
    if op == "invoice":
        return {
            "numbers": re.findall(r"(?<!\d)\d{8,20}(?!\d)", text)[:30],
            "dates": re.findall(r"\d{4}[-年/.]\d{1,2}[-月/.]\d{1,2}", text)[:30],
            "amounts": re.findall(r"[¥￥$]?\d[\d,]{0,16}\.\d{2}", text)[:30],
        }
    if op == "low_confidence":
        rows = [r for r in rows if r["score"] < a["confidence"]]
    if op == "search":
        rows = [r for r in rows if a["old"] in r["text"]]
    return {"blocks": rows[:100], "total": len(rows)}


def pdf(op, a, data):
    fitz = advanced_media.pymupdf
    with advanced_media._pdf_lock, fitz.open(stream=data[0], filetype="pdf") as doc:
        if not 1 <= len(doc) <= 500 or doc.needs_pass:
            raise ValueError
        if op == "bookmarks":
            return {"bookmarks": doc.get_toc()[:500]}
        if op == "set_bookmarks":
            if len(a["labels"]) != len(doc):
                raise ValueError
            doc.set_toc([[1, t, i] for i, t in enumerate(a["labels"], 1)])
        elif op == "annotations":
            return {
                "annotations": [
                    {"page": p.number + 1, "type": m.type[1], "text": m.info["content"][:256]}
                    for p in doc
                    for m in p.annots()
                ][:200]
            }
        elif op == "annotate":
            p = doc[a["page"] - 1]
            point = fitz.Point(a["x"], a["y"])
            if point not in p.rect:
                raise ValueError
            p.add_text_annot(point, a["text"])
        elif op in ("fields", "fill"):
            values = a.get("replacements", {})
            fields = []
            for p in doc:
                for w in p.widgets():
                    fields.append(w.field_name)
                    if w.field_name in values:
                        if w.field_type != fitz.PDF_WIDGET_TYPE_TEXT:
                            raise ValueError
                        w.field_value = values[w.field_name]
                        w.update()
            if op == "fields":
                return {"names": fields[:500]}
            if set(values) - set(fields):
                raise ValueError
        elif op in ("redact", "highlight"):
            count = 0
            for p in doc:
                found = p.search_for(a["old"])
                count += len(found)
                if count > 2000:
                    raise ValueError
                if not found:
                    continue
                if op == "highlight":
                    p.add_highlight_annot(found)
                else:
                    for rect in found:
                        p.add_redact_annot(rect, fill=(0, 0, 0))
                    p.apply_redactions()
            if not count:
                raise ValueError
        elif op == "split":
            files = {}
            if len(doc) > 200:
                raise ValueError
            for i in range(len(doc)):
                with fitz.open() as part:
                    part.insert_pdf(doc, from_page=i, to_page=i)
                    files[f"{i + 1:03}.pdf"] = part.tobytes(deflate=True)
                    if sum(map(len, files.values())) > 32 * 1024**2:
                        raise ValueError
            return "zip", local_zip._pack(files)[0][1]
        elif op == "searchable":
            page = doc[a["page"] - 1]
            zoom = min(2, 2000 / max(page.rect.width, page.rect.height))
            pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), colorspace=fitz.csRGB)
            rows = blocks(Image.frombytes("RGB", (pix.width, pix.height), pix.samples))
            if not rows:
                raise ValueError
            with fitz.open() as out:
                p = out.new_page(width=pix.width, height=pix.height)
                p.insert_image(p.rect, pixmap=pix)
                for r in rows:
                    x, y, right, bottom = r["bounds"]
                    size = min(bottom - y, (right - x) / max(1, len(r["text"])))
                    p.insert_text((x, bottom), r["text"], fontname="china-s", fontsize=max(1, size), render_mode=3)
                return "pdf", out.tobytes(deflate=True)
        return "pdf", doc.tobytes(garbage=4, deflate=True)

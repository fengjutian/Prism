"""PowerPoint review and copy-on-write redesign for authorized local presentations."""

from __future__ import annotations

import hashlib
import io
import json
import math
import re
import shutil
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path
from zipfile import ZipFile

from PIL import Image, ImageDraw, ImageFont, ImageOps
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE
from pptx.enum.shapes import MSO_SHAPE, MSO_SHAPE_TYPE, PP_PLACEHOLDER
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.oxml.xmlchemy import OxmlElement
from pptx.util import Pt

from prism_tools.engines.local import local_office

try:
    import pymupdf
except ImportError:
    pymupdf = None

CJK = re.compile(r"[\u3400-\u9fff]")
NOTES = (PP_PLACEHOLDER.FOOTER, PP_PLACEHOLDER.DATE, PP_PLACEHOLDER.SLIDE_NUMBER)


def leaves(shapes, transform=(0, 0, 1, 1), depth=0):
    """Map group child coordinates into slide coordinates, including nested scaling."""
    if depth > 16:
        raise ValueError("Group nesting limit")
    dx, dy, sx, sy = transform
    for s in shapes:
        if None in (s.left, s.top, s.width, s.height):
            continue
        x, y, w, h = dx + sx * s.left, dy + sy * s.top, sx * s.width, sy * s.height
        if s.shape_type == MSO_SHAPE_TYPE.GROUP:
            xf = s._element.grpSpPr.xfrm
            if xf is None or not xf.chExt.cx or not xf.chExt.cy:
                continue
            ax, ay = w / xf.chExt.cx, h / xf.chExt.cy
            yield from leaves(s.shapes, (x - ax * xf.chOff.x, y - ay * xf.chOff.y, ax, ay), depth + 1)
        elif w > 0 and h > 0:
            yield s, (x, y, w, h), depth


def kind(s):
    if s.has_table:
        return "table"
    if s.has_chart:
        return "chart"
    if s.shape_type == MSO_SHAPE_TYPE.PICTURE:
        return "picture"
    if s.has_text_frame and s.text.strip():
        return "text"
    return "graphic"


def series(table):
    if len(table.columns) != 2 or not 3 <= len(table.rows) <= 13:
        return None
    labels, values = [], []
    for row in list(table.rows)[1:]:
        a, b = row.cells
        if not a.text.strip() or not re.fullmatch(r"[+-]?\d+(?:\.\d+)?", b.text.strip()):
            return None
        value = float(b.text)
        if not math.isfinite(value):
            return None
        labels.append(a.text)
        values.append(value)
    return labels, values


def summary(text, limit=96):
    sentences = [p.strip() for p in re.split(r"(?<=[。！？；])|\n+", text) if p.strip()]
    if len(text) <= limit:
        return text
    lead = sentences[0] if sentences else text
    evidence = next((s for s in sentences[1:] if re.search(r"\d|风险|建议|因此", s)), "")
    return (lead[: limit // 2] + "…" if len(lead) > limit // 2 else lead) + evidence[: limit // 2]


def analyze(deck, slide, number):
    width, height = deck.slide_width, deck.slide_height
    records = []
    weight = cx = cy = 0
    issues = []
    text = []
    evidence = {}
    for shape, (x, y, w, h), depth in leaves(slide.shapes):
        role = kind(shape)
        if role == "graphic":
            continue
        if len(records) >= 400:
            raise ValueError("Too many objects on one slide")
        key = f"{number}:{shape.shape_id}"
        rect = (x, y, w, h)
        if x < 0 or y < 0 or x + w > width + 100 or y + h > height + 100:
            issues.append(["outside", key])
        if role == "picture":
            iw, ih = shape.image.size
            dpi = min(iw * 914400 / w, ih * 914400 / h)
            if dpi < 100:
                issues.append(["low_resolution", key, round(dpi)])
        if role == "table" and series(shape.table):
            issues.append(["chart_candidate", key])
        if role == "table" and len(evidence) < 3:
            evidence[key] = [
                [cell.text[:60] for cell in list(row.cells)[:6]]
                for row in list(shape.table.rows)[:8]
            ]
        if role == "chart" and len(evidence) < 3:
            evidence[key] = [
                {"name": item.name[:80], "values": list(item.values[:12])}
                for item in list(shape.chart.series)[:4]
            ]
        if role == "text":
            text.append(shape.text)
        mass = w * h * (1.25 if role in ("chart", "picture") else 1)
        weight += mass
        cx += mass * (x + w / 2)
        cy += mass * (y + h / 2)
        for other, other_role, (a, b, c, d), _ in records:
            iw = min(x + w, a + c) - max(x, a)
            ih = min(y + h, b + d) - max(y, b)
            if iw > Pt(2) and ih > Pt(2) and iw * ih > 0.03 * min(w * h, c * d):
                if (role == "picture" and w * h > 0.85 * width * height) or (
                    other_role == "picture" and c * d > 0.85 * width * height
                ):
                    continue
                issues.append(["overlap", other, key, other_role, role])
        records.append((key, role, rect, depth))
    center = [round(cx / weight / width, 3), round(cy / weight / height, 3)] if weight else None
    if center and (abs(center[0] - 0.5) > 0.17 or abs(center[1] - 0.5) > 0.22):
        issues.append(["balance", *center])
    roles = [r[1] for r in records]
    category = next((r for r in ("chart", "table", "picture") if r in roles), None)
    if not category:
        category = "cover" if number == 1 and len(text) <= 2 and sum(map(len, text)) < 100 else "content"
        if any(d for *_, d in records):
            category = "diagram"
    notes = slide.notes_slide.notes_text_frame if slide.has_notes_slide else None
    return {
        "page": number,
        "type": category,
        "layout": slide.slide_layout.name,
        "summary": summary("\n".join(text)),
        "notes_excerpt": notes.text[:240] if notes else "",
        "data_excerpt": evidence,
        "center": center,
        "issues": issues[:60],
        "objects": [{"key": k, "type": r, "depth": d} for k, r, _, d in records[:60]],
    }


@lru_cache(maxsize=1)
def fonts():
    available = {}
    if shutil.which("fc-list"):
        result = subprocess.run(["fc-list", "--format=%{family}\n"], capture_output=True, timeout=5)
        for line in result.stdout.decode("utf8", "replace").splitlines():
            for family in line.split(","):
                available[family.casefold()] = family
    else:
        for folder in (Path("C:/Windows/Fonts"), Path("/System/Library/Fonts")):
            for path in folder.glob("*.[to][tt][fc]"):
                try:
                    name = ImageFont.truetype(str(path), 12).getname()[0]
                    available[name.casefold()] = name
                except OSError:
                    continue
    return available


def typography(shape, title, scale):
    note = shape.is_placeholder and shape.placeholder_format.type in NOTES
    note = note or shape.text.strip().startswith(("注：", "来源：", "资料来源：", "Source:"))
    size = (32 if title else 12 if note else 20) * scale
    for p in shape.text_frame.paragraphs:
        for run in p.runs:
            if not run.text:
                continue
            run.font.size = Pt(size)
            if title:
                run.font.bold = True
            if CJK.search(run.text):
                props = run._r.get_or_add_rPr()
                east = props.find(qn("a:ea"))
                family = east.get("typeface") if east is not None else run.font.name or p.font.name
                if not family or family.startswith("+") or family.casefold() in fonts():
                    continue
                for candidate in ("Microsoft YaHei", "Noto Sans CJK SC", "PingFang SC", "SimHei", "DengXian"):
                    if candidate.casefold() in fonts():
                        if east is None:
                            east = OxmlElement("a:ea")
                            props.append(east)
                        east.set("typeface", candidate)
                        run.font.name = candidate
                        break


def arrange(deck, slide):
    width, height = deck.slide_width, deck.slide_height
    units = [
        s
        for s in slide.shapes
        if not s.rotation
        and kind(s) in ("text", "chart", "table", "picture")
        and None not in (s.left, s.top, s.width, s.height)
        and s.width * s.height < 0.8 * width * height
    ]
    # Only snap nearby edges and distribute like-sized items within the original span.
    for axis, cross, extent, other in (("left", "top", "width", "height"), ("top", "left", "height", "width")):
        groups = []
        for shape in sorted(units, key=lambda s: getattr(s, cross)):
            if not groups or abs(getattr(shape, cross) - getattr(groups[-1][0], cross)) > Pt(6):
                groups.append([])
            groups[-1].append(shape)
        for group in groups:
            if len(group) < 2 or max(getattr(s, other) for s in group) > 1.4 * min(
                getattr(s, other) for s in group
            ):
                continue
            row = sorted(group, key=lambda s: getattr(s, axis))
            start = getattr(row[0], axis)
            end = getattr(row[-1], axis) + getattr(row[-1], extent)
            gap = (end - start - sum(getattr(s, extent) for s in row)) / (len(row) - 1)
            if gap < 0:
                continue
            baseline = round(sum(getattr(s, cross) for s in row) / len(row))
            for s in row:
                x, y = (round(start), baseline) if axis == "left" else (baseline, round(start))
                s.left, s.top = x, y
                start += getattr(s, extent) + gap
    for s in units:
        x, y, w, h = s.left, s.top, s.width, s.height
        if w <= width and h <= height:
            s.left, s.top = max(0, min(x, width - w)), max(0, min(y, height - h))


def refresh(deck, slide):
    """Recompose a simple title/content page, retaining its original theme and text runs."""
    title = slide.shapes.title
    if title is None or len(slide.shapes) != 2 or slide._element.find(qn("p:timing")) is not None:
        return
    body = next(s for s in slide.shapes if s != title)
    if not body.is_placeholder or kind(body) != "text":
        return
    w, h = deck.slide_width, deck.slide_height
    for shape, top, height in ((title, 0.075, 0.16), (body, 0.285, 0.60)):
        shape.left, shape.top = int(0.075 * w), int(top * h)
        shape.width, shape.height = int(0.85 * w), int(height * h)
        shape.text_frame.word_wrap = True
        shape.text_frame.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
    for paragraph in body.text_frame.paragraphs:
        paragraph.space_after = Pt(9)


def replace_image(slide, shape, path, read_image):
    if not read_image or Path(path).suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"}:
        raise ValueError("Expected an authorized image")
    blob = read_image(path)
    if len(blob) > 12 * 1024**2:
        raise ValueError("Image too large")
    with Image.open(io.BytesIO(blob)) as image:
        if image.width * image.height > 24000000 or image.format not in {"PNG", "JPEG", "WEBP"}:
            raise ValueError("Unsupported image")
        if image.width * image.height <= math.prod(shape.image.size):
            raise ValueError("Replacement must have higher resolution")
        buf = io.BytesIO()
        source = ImageOps.exif_transpose(image)
        ratio = shape.width / shape.height
        size = min(source.width, round(source.height * ratio)), min(source.height, round(source.width / ratio))
        if min(size) < 1 or math.prod(size) <= math.prod(shape.image.size):
            raise ValueError("Replacement too small after cropping")
        ImageOps.fit(source.convert("RGBA"), size).save(buf, "PNG")
    _, rid = slide.part.get_or_add_image_part(buf)
    shape._element.blipFill.blip.set(qn("r:embed"), rid)
    shape.crop_left = shape.crop_top = shape.crop_right = shape.crop_bottom = 0


def insert_after(deck, slide):
    if len(deck.slides) >= 500:
        raise ValueError("Too many slides")
    position = deck.slides.index(slide) + 1
    page = deck.slides.add_slide(slide.slide_layout)
    ids = deck.slides._sldIdLst
    ids.insert(position, ids[-1])
    return page


def chunks(text, limit=78):
    result = []
    for line in text.splitlines():
        while len(line) > limit:
            cut = max(line.rfind(mark, 0, limit) for mark in "。；，. ") + 1
            cut = cut if cut > limit // 2 else limit
            result.append(line[:cut])
            line = line[cut:]
        if line.strip():
            result.append(line)
    return result


def reflow(deck, slide, options):
    title = slide.shapes.title
    body = [s for s in slide.shapes if s != title and kind(s) == "text"]
    if not title or len(body) != 1 or len(slide.shapes) != 2:
        return
    box = body[0]
    if not box.is_placeholder or not title.is_placeholder or slide._element.find(qn("p:timing")) is not None:
        return
    if any(run.hyperlink.address for p in box.text_frame.paragraphs for run in p.runs):
        return
    original = box.text
    lines = chunks(original, 33)
    if options.get("summarize") and len(original) > 140:
        notes = slide.notes_slide.notes_text_frame
        if notes is None:
            return
        notes.add_paragraph().text = original
        lines = chunks(summary(original, 120), 33)
    elif not options.get("split") or len(lines) <= 5:
        return
    if len(lines) > 5 and not options.get("split"):
        return
    page = slide
    for offset in range(0, len(lines), 5):
        if offset:
            page = insert_after(deck, page)
            page.shapes.title.text = f"{title.text} ({1 + offset // 5})"
        target = page.placeholders[box.placeholder_format.idx]
        target.text = "\n".join(lines[offset : offset + 5])
        target.text_frame.word_wrap = True
        target.text_frame.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
        typography(target, False, deck.slide_height / 6858000)


def add_chart(deck, slide, table):
    labels, values = series(table)
    info = CategoryChartData()
    info.categories = labels
    heading = table.cell(0, 1).text or "Value"
    info.add_series(heading, values)
    page = insert_after(deck, slide)
    w, h = deck.slide_width, deck.slide_height
    title = page.shapes.title
    if title is None:
        title = page.shapes.add_textbox(int(0.06 * w), int(0.04 * h), int(0.9 * w), int(0.12 * h))
    title.text = heading
    page.shapes.add_chart(
        XL_CHART_TYPE.COLUMN_CLUSTERED, int(0.08 * w), int(0.24 * h), int(0.84 * w), int(0.65 * h), info
    )


def diagram(deck, slide, plan):
    style = plan["kind"]
    labels = plan["labels"]
    if (
        not isinstance(labels, list)
        or not 2 <= len(labels) <= 8
        or any(not isinstance(t, str) or len(t) > 60 for t in labels)
    ):
        raise ValueError("Expected 2-8 short labels")
    if style == "matrix" and len(labels) != 4:
        raise ValueError("Expected four quadrants")
    types = {
        "flow": MSO_SHAPE.CHEVRON,
        "matrix": MSO_SHAPE.ROUNDED_RECTANGLE,
        "pyramid": MSO_SHAPE.TRAPEZOID,
        "architecture": MSO_SHAPE.RECTANGLE,
        "funnel": MSO_SHAPE.TRAPEZOID,
    }
    form = types[style]
    page = insert_after(deck, slide)
    w, h = deck.slide_width, deck.slide_height
    title = page.shapes.title
    if title is None:
        title = page.shapes.add_textbox(int(0.06 * w), int(0.04 * h), int(0.9 * w), int(0.12 * h))
    title.text = plan["title"]
    count = len(labels)
    for i, text in enumerate(labels):
        if style == "matrix":
            x, y, bw, bh = 0.08 + 0.43 * (i % 2), 0.23 + 0.34 * (i // 2), 0.41, 0.32
        elif style == "flow":
            x, y, bw, bh = 0.05 + i * 0.9 / count, 0.37, 0.88 / count, 0.33
        else:
            ratio = (i + 1) / count if style == "pyramid" else (count - i) / count
            bw = 0.84 if style == "architecture" else 0.35 + 0.5 * ratio
            x, y, bh = (1 - bw) / 2, 0.23 + i * 0.69 / count, 0.65 / count
        shape = page.shapes.add_shape(form, int(w * x), int(h * y), int(w * bw), int(h * bh))
        if style == "funnel":
            shape._element.spPr.xfrm.set("flipV", "1")
        shape.text = text
        shape.text_frame.vertical_anchor = MSO_ANCHOR.MIDDLE
        shape.text_frame.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
        for p in shape.text_frame.paragraphs:
            p.alignment = PP_ALIGN.CENTER
            p.font.size = Pt(17)


def compare(original, updated, before, after):
    office = shutil.which("soffice") or shutil.which("libreoffice")
    if not office or not pymupdf:
        raise ValueError("Preview requires LibreOffice and PyMuPDF")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        files = [root / "before.pptx", root / "after.pptx"]
        for path, content in zip(files, (original, updated), strict=True):
            path.write_bytes(content)
        subprocess.run(
            [
                office,
                f"-env:UserInstallation={(root / 'profile').as_uri()}",
                "--headless",
                "--convert-to",
                "pdf",
                "--outdir",
                str(root),
                *map(str, files),
            ],
            timeout=55,
            check=True,
            capture_output=True,
        )
        sheet = Image.new("RGB", (1920, 800), "#edf2f7")
        draw = ImageDraw.Draw(sheet)
        for i, (path, num) in enumerate(zip(files, (before, after), strict=True)):
            with pymupdf.open(path.with_suffix(".pdf")) as pdf:
                page = pdf[num - 1]
                scale = min(934 / page.rect.width, 730 / page.rect.height)
                pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
                image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                sheet.paste(image, (i * 960 + (960 - image.width) // 2, 44))
                draw.text((i * 960 + 14, 12), f"{path.stem.upper()}    {num}", fill="#142436")
        buf = io.BytesIO()
        sheet.crop((0, 0, 1920, 44 + image.height + 12)).save(buf, "PNG")
        return "png", buf.getvalue()


def illustrate(deck, slide, spec, read_image):
    path = spec["image"]
    if not read_image or Path(path).suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"}:
        raise ValueError("Expected an authorized illustration")
    blob = read_image(path)
    if len(blob) > 12 * 1024**2:
        raise ValueError("Image too large")
    with Image.open(io.BytesIO(blob)) as image:
        if image.width * image.height > 24000000 or image.format not in {"PNG", "JPEG", "WEBP"}:
            raise ValueError("Unsupported image")
        image = ImageOps.exif_transpose(image)
        image.thumbnail((2400, 1800))
        buf = io.BytesIO()
        image.convert("RGBA").save(buf, "PNG")
        scale = min(0.86 * deck.slide_width / image.width, 0.65 * deck.slide_height / image.height)
        w, h = int(image.width * scale), int(image.height * scale)
    page = insert_after(deck, slide)
    title = page.shapes.title
    if title is None:
        title = page.shapes.add_textbox(int(0.06 * deck.slide_width), Pt(16), int(0.88 * deck.slide_width), Pt(60))
    title.text = spec["title"]
    page.shapes.add_picture(buf, (deck.slide_width - w) // 2, int(0.56 * deck.slide_height) - h // 2, w, h)
    if spec.get("notes"):
        page.notes_slide.notes_text_frame.text = spec["notes"]


def restore(blob, version):
    with ZipFile(local_office._source(blob)) as archive:
        if archive.getinfo("versions.json").file_size > 8192:
            raise ValueError("Invalid version manifest")
        manifest = json.loads(archive.read("versions.json"))
        if type(version) is not int or not 1 <= version <= len(manifest) <= 8:
            raise ValueError("Invalid version")
        entry = manifest[version - 1]
        name = f"v{version:03}.pptx"
        if entry["file"] != name:
            raise ValueError("Invalid version file")
        content = archive.read(name)
        if hashlib.sha256(content).hexdigest() != entry["sha256"]:
            raise ValueError("Version checksum mismatch")
        return content


def execute(op, deck, data, options, read_image=None):
    if op == "review":
        return {
            "version": hashlib.sha256(data[0]).hexdigest(),
            "pages": [analyze(deck, s, i) for i, s in enumerate(deck.slides, 1)],
        }
    if op == "rollback":
        return "pptx", data[0]
    if op == "versions":
        buf = io.BytesIO()
        manifest = []
        with ZipFile(buf, "w") as archive:
            for i, body in enumerate(data, 1):
                pages = len(Presentation(local_office._source(body)).slides)
                name = f"v{i:03}.pptx"
                manifest.append({"file": name, "pages": pages, "sha256": hashlib.sha256(body).hexdigest()})
                archive.writestr(name, body)
            archive.writestr("versions.json", json.dumps(manifest))
        return "zip", buf.getvalue()
    slides = list(deck.slides)
    valid = set(range(1, len(slides) + 1))
    selected = set(options.get("pages", valid))
    preview = options.get("preview")
    if not selected or not selected <= valid or (preview is not None and preview not in valid):
        raise ValueError("Invalid page")
    replacements = dict(options.get("images", {}))
    if len(replacements) > 10:
        raise ValueError("Too many images")
    plan = options.get("diagram")
    illustration = options.get("illustration")
    if illustration and illustration["page"] not in selected:
        raise ValueError("Illustration anchor not selected")
    if plan and plan["page"] not in selected:
        raise ValueError("Diagram anchor not selected")
    for i in sorted(selected, reverse=True):
        slide = slides[i - 1]
        for shape, _, depth in list(leaves(slide.shapes)):
            key = f"{i}:{shape.shape_id}"
            if kind(shape) == "picture" and key in replacements:
                replace_image(slide, shape, replacements.pop(key), read_image)
            if kind(shape) == "table" and options.get("charts") and series(shape.table):
                add_chart(deck, slide, shape.table)
            if (
                not depth
                and kind(shape) == "text"
                and (shape.is_placeholder or shape.shape_type == MSO_SHAPE_TYPE.TEXT_BOX)
                and options.get("typography", True)
            ):
                typography(shape, shape == slide.shapes.title, deck.slide_height / 6858000)
        if plan and plan["page"] == i:
            diagram(deck, slide, plan)
        if illustration and illustration["page"] == i:
            illustrate(deck, slide, illustration, read_image)
        if options.get("layout", True):
            arrange(deck, slide)
        if options.get("refresh"):
            refresh(deck, slide)
        reflow(deck, slide, options)
    if replacements:
        raise ValueError("Image target missing")
    ext, body = local_office._save(deck, "pptx")
    Presentation(local_office._source(body))
    if preview:
        return compare(data[0], body, preview, deck.slides.index(slides[preview - 1]) + 1)
    return ext, body

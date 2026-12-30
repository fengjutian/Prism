"""Bounded, offline picture checks and editable saliency crops."""

import hashlib
import io

from PIL import Image, ImageChops, ImageFilter, ImageOps, ImageStat
from pptx.enum.shapes import MSO_SHAPE_TYPE


def inspect_image(data):
    with Image.open(io.BytesIO(data)) as src:
        if src.format not in {"PNG", "JPEG", "WEBP"} or src.width * src.height > 24_000_000:
            raise ValueError
        img = ImageOps.exif_transpose(src).convert("RGBA")
    w, h = img.size
    img.thumbnail((160, 160))
    rgb = Image.new("RGB", img.size, "white")
    rgb.paste(img, mask=img.getchannel("A"))
    gray = rgb.convert("L")
    issues = []
    if min(w, h) < 480:
        issues.append("low_resolution")
    if max(ImageStat.Stat(rgb).stddev) < 4:
        issues.append("blank")
    elif ImageStat.Stat(ImageChops.difference(gray, gray.filter(ImageFilter.GaussianBlur(2)))).rms[0] < 1.2:
        issues.append("low_detail")
    pixels = gray.resize((9, 8)).tobytes()
    fingerprint = sum(
        int(pixels[y * 9 + x] > pixels[y * 9 + x + 1]) << (8 * y + x) for y in range(8) for x in range(8)
    )
    return {
        "width": w,
        "height": h,
        "issues": issues,
        "sha256": hashlib.sha256(data).hexdigest(),
        "hash": fingerprint,
    }


def duplicate(info, previous):
    return any(
        info["sha256"] == p["sha256"]
        or (5 < info["hash"].bit_count() < 59 and (info["hash"] ^ p["hash"]).bit_count() <= 3)
        for p in previous
    )


def crop(pic, image, target):
    # Include chromatic contrast to protect subjects on flat backgrounds.
    thumb = image.convert("RGBA")
    thumb.thumbnail((96, 96))
    flat = Image.new("RGB", thumb.size, "white")
    flat.paste(thumb, mask=thumb.getchannel("A"))
    horizontal = image.width / image.height > target
    if not horizontal:
        flat = flat.transpose(Image.Transpose.TRANSPOSE)
    width, height = flat.size
    fraction = target * image.height / image.width if horizontal else image.width / (target * image.height)
    visible = max(1, round(width * fraction))
    if visible >= width or height < 3:
        start = (1 - fraction) / 2
    else:
        corners = [flat.getpixel((x, y)) for x in (0, width - 1) for y in (0, height - 1)]
        bg = tuple(sorted(channel)[1] for channel in zip(*corners, strict=True))
        colors = ImageChops.difference(flat, Image.new("RGB", flat.size, bg)).convert("L")
        edges = flat.convert("L").filter(ImageFilter.FIND_EDGES)
        weights = [
            sum(colors.getpixel((x, y)) + 3 * edges.getpixel((x, y)) for y in range(1, height - 1))
            if 0 < x < width - 1
            else 0
            for x in range(width)
        ]
        center = (width - visible) / 2

        def score(i):
            return sum(weights[i : i + visible]) - abs(i - center) * sum(weights) * 0.06 / width

        offset = max(range(width - visible + 1), key=score) if sum(weights) else center
        start = (1 - fraction) * offset / (width - visible)
    end = max(0, 1 - fraction - start)
    if horizontal:
        pic.crop_left, pic.crop_right = start, end
    else:
        pic.crop_top, pic.crop_bottom = start, end


def audit(deck):
    results = []
    seen = []
    cache = {}
    for page, slide in enumerate(deck.slides, 1):
        for shape in slide.shapes:
            if shape.shape_type != MSO_SHAPE_TYPE.PICTURE or min(shape.width, shape.height) < 914400:
                continue
            try:
                blob = shape.image.blob
                digest = hashlib.sha256(blob).digest()
                if digest not in cache:
                    cache[digest] = inspect_image(blob)
                info = {**cache[digest], "issues": list(cache[digest]["issues"])}
            except (OSError, ValueError, Image.DecompressionBombError):
                results.append({"page": page, "issues": ["unsupported_image"]})
                continue
            if duplicate(info, seen):
                info["issues"].append("possible_duplicate")
            seen.append(info)
            w = info["width"] * (1 - shape.crop_left - shape.crop_right)
            h = info["height"] * (1 - shape.crop_top - shape.crop_bottom)
            if min(w, h) <= 0 or abs(w * shape.height / (h * shape.width) - 1) > 0.03:
                info["issues"].append("distortion")
            if min(w / shape.width, h / shape.height) * 914400 < 90:
                info["issues"].append("low_effective_dpi")
            results.append({"page": page, **{k: v for k, v in info.items() if k != "hash"}})
    return results

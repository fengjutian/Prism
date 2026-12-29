"""In-memory image and PDF transforms, fixed MP4 commands on private copies."""

from __future__ import annotations

import io
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageOps
from pypdf import PdfReader, PdfWriter


def _pictures(inputs):
    pictures = []
    budget = 20_000_000
    for data in inputs:
        with Image.open(io.BytesIO(data), formats=("JPEG", "PNG", "WEBP")) as src:
            budget -= src.width * src.height
            if budget < 0 or max(src.size) > 16000:
                raise ValueError
            fmt = src.format
            item = ImageOps.exif_transpose(src).convert("RGBA")
            item.info.clear()
            pictures.append(item)
    return pictures, fmt


def image(op, a, inputs):
    pics, fmt = _pictures(inputs)
    pic = pics[0]
    target = "png"
    if op == "info":
        return {"width": pic.width, "height": pic.height, "format": fmt}
    if op == "resize":
        pic.thumbnail((a["width"], a["height"]), Image.Resampling.LANCZOS)
    elif op == "rotate":
        pic = pic.rotate(-a["angle"], expand=True)
    elif op == "crop":
        x, y = a["x"], a["y"]
        right, bottom = x + a["width"], y + a["height"]
        if right > pic.width or bottom > pic.height:
            raise ValueError
        pic = pic.crop((x, y, right, bottom))
    elif op == "convert":
        target = a["format"]
        if target == "jpeg":
            pic = pic.convert("RGB")
    elif op == "join":
        w, h = sum(i.width for i in pics), max(i.height for i in pics)
        if w * h > 20_000_000 or w > 16000:
            raise ValueError
        pic = Image.new("RGBA", (w, h))
        offset = 0
        for i in pics:
            pic.paste(i, (offset, 0))
            offset += i.width
    else:
        raise ValueError
    buf = io.BytesIO()
    pic.save(buf, format=target.upper())
    return target, buf.getvalue()


def pdf(op, a, inputs):
    buf = io.BytesIO()
    if op == "images":
        images = [i.convert("RGB") for i in _pictures(inputs)[0]]
        images[0].save(buf, format="PDF", save_all=True, append_images=images[1:])
        return "pdf", buf.getvalue()
    readers = [PdfReader(io.BytesIO(b)) for b in inputs]
    if any(r.is_encrypted for r in readers) or sum(len(r.pages) for r in readers) > 500:
        raise ValueError
    pages = readers[0].pages
    if op == "info":
        metadata = readers[0].metadata or {}
        return {
            "pages": len(pages),
            "sizes_pt": [[float(p.mediabox.width), float(p.mediabox.height)] for p in pages],
            "rotations": [int(p.rotation or 0) for p in pages],
            "metadata": {
                key: str(metadata.get(key, ""))[:256]
                for key in ("/Title", "/Author", "/Subject", "/Creator", "/Producer", "/CreationDate", "/ModDate")
                if metadata.get(key) not in (None, "")
            },
        }
    if op == "text":
        text = pages[a["page"] - 1].extract_text()
        return {
            "text": text[:32000],
            "chars": len(text),
            "has_text": bool(text.strip()),
            "truncated": len(text) > 32000,
        }
    writer = PdfWriter()
    if op == "select":
        for n in a["pages"]:
            writer.add_page(pages[n - 1])
    elif op == "rotate":
        if max(a["pages"]) > len(pages):
            raise ValueError
        for n, page in enumerate(pages, 1):
            writer.add_page(page.rotate(a["angle"]) if n in a["pages"] else page)
    elif op == "merge":
        for r in readers:
            for page in r.pages:
                writer.add_page(page)
    else:
        raise ValueError
    writer.write(buf)
    return "pdf", buf.getvalue()


def _run(program, args, cwd):
    binary = shutil.which(program)
    if not binary:
        raise FileNotFoundError
    return subprocess.run(
        [binary, "-v", "error", *args],
        cwd=cwd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=35,
        check=True,
    ).stdout


def video(op, a, data):
    if data[4:8] != b"ftyp":
        raise ValueError
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / "source.mp4"
        source.write_bytes(data)
        common = ["-protocol_whitelist", "file", "-f", "mov", "-enable_drefs", "0", "-use_absolute_path", "0"]
        raw = _run(
            "ffprobe",
            [
                *common,
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=codec_name,width,height:format=duration",
                "-of",
                "json",
                source.name,
            ],
            tmp,
        )
        info = json.loads(raw)
        stream = info["streams"][0]
        w, h = stream["width"], stream["height"]
        duration = float(info["format"]["duration"])
        if not (0 < w <= 4096 and 0 < h <= 4096 and w * h <= 9000000 and 0 < duration <= 86400):
            raise ValueError
        if op == "info":
            return {**stream, "duration": duration}
        args = ["-nostdin", "-threads", "2", *common]
        if "seconds" in a:
            if a["seconds"] >= duration:
                raise ValueError
            args.extend(["-ss", str(a["seconds"])])
        elif duration > 300:
            raise ValueError
        args.extend(["-i", source.name, "-map", "0:v:0", "-map_metadata", "-1", "-map_chapters", "-1"])
        ext = "mp4"
        if op == "frame":
            ext = "png"
            args += ["-frames:v", "1"]
        elif op == "gif":
            ext = "gif"
            args += ["-t", str(a["duration"]), "-vf", "fps=8,scale=320:320:force_original_aspect_ratio=decrease"]
        elif op == "mute":
            args += ["-an", "-c:v", "copy"]
        elif op in {"trim", "resize"}:
            args += [
                "-map",
                "0:a:0?",
                "-c:a",
                "aac",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-pix_fmt",
                "yuv420p",
            ]
            if op == "trim":
                args += ["-t", str(a["duration"]), "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2"]
            else:
                width = a["width"] // 2 * 2
                if width * h / w > 4096:
                    raise ValueError
                args += ["-vf", f"scale={width}:-2"]
        else:
            raise ValueError
        output = Path(tmp) / ("result." + ext)
        _run("ffmpeg", [*args, "-threads", "2", "-fs", "17000000", output.name], tmp)
        if not 0 < output.stat().st_size <= 16 * 1024**2:
            raise ValueError
        return ext, output.read_bytes()

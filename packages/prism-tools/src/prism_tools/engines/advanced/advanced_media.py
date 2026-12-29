import io
import json
import tempfile
import threading
from pathlib import Path

from PIL import Image, ImageEnhance, ImageOps

from prism_tools.engines.local import local_visual
from prism_tools.engines.shared.recognition import blocks as recognition_blocks
from prism_tools.engines.shared.recognition import lines as recognition_lines

try:
    import pymupdf
except ImportError:
    pymupdf = None

_pdf_lock = threading.Lock()


def _ocr(data, recognize=None):
    """OCR 一张位图，返回 `{text, blocks, average_score}`。

    `recognize` 是宿主要注的识别入口：宿主有自己的 OCR 配置（引擎可换、
    可被显式关闭），这时由宿主决定返回什么；没注入时用包内的 rapidocr。
    """
    if recognize is not None:
        return recognize(data)
    rows = recognition_blocks(data)
    text = "\n".join(" ".join(line) for line in recognition_lines(rows))
    return {
        "text": text[:32000],
        "blocks": rows[:100],
        "average_score": round(sum(r["score"] for r in rows) / len(rows), 4) if rows else 0,
    }


def pdf(op, a, inputs, *, recognize=None):
    if pymupdf is None:
        raise ImportError("Install prism-tools[office] for advanced PDF operations")
    with _pdf_lock, pymupdf.open(stream=inputs[0], filetype="pdf") as doc:
        if doc.needs_pass or not 1 <= len(doc) <= 500:
            raise ValueError
        if op in ("render", "ocr", "tables"):
            page = doc[a["page"] - 1]
            if op == "tables":
                return {
                    "tables": [
                        [[str(c or "")[:120] for c in row[:20]] for row in t.extract()[:50]]
                        for t in page.find_tables().tables[:4]
                    ]
                }
            scale = min(3, 2500 / max(page.rect.width, page.rect.height))
            png = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csRGB).tobytes("png")
            return _ocr(png, recognize) if op == "ocr" else ("png", png)
        if op == "delete_pages":
            remove = set(a["pages"])
            if not remove < set(range(1, len(doc) + 1)):
                raise ValueError
            doc.select([i for i in range(len(doc)) if i + 1 not in remove])
        elif op == "number":
            for i, page in enumerate(doc, 1):
                page.insert_text((page.rect.width / 2, page.rect.height - 14), str(i))
        elif op == "watermark":
            with pymupdf.open(stream=inputs[1], filetype="pdf") as stamp:
                if len(stamp) != 1:
                    raise ValueError
                for page in doc:
                    page.show_pdf_page(page.rect, stamp, 0)
        return "pdf", doc.tobytes(garbage=4, deflate=True)


def image(op, a, inputs, *, recognize=None):
    pics, _ = local_visual._pictures(inputs)
    pic = pics[0]
    if op == "contact_sheet":
        n, w = a["column"], a["width"]
        if n * w * w * ((len(pics) + n - 1) // n) > 20000000:
            raise ValueError
        pic = Image.new("RGBA", (n * w, w * ((len(pics) + n - 1) // n)), "white")
        for i, p in enumerate(pics):
            p.thumbnail((w, w))
            pic.alpha_composite(p, ((i % n) * w + (w - p.width) // 2, (i // n) * w + (w - p.height) // 2))
    elif op == "flip":
        pic = (ImageOps.mirror if a["axis"] == "horizontal" else ImageOps.flip)(pic)
    elif op == "enhance":
        pic = ImageEnhance.Contrast(ImageEnhance.Brightness(pic).enhance(a["brightness"])).enhance(a["contrast"])
    elif op == "watermark":
        p = pics[1]
        p.thumbnail(pic.size)
        p.putalpha(p.getchannel("A").point(lambda v: v * a["opacity"]))
        pic.alpha_composite(p, (pic.width - p.width, pic.height - p.height))
    buf = io.BytesIO()
    if op == "compress":
        bg = Image.new("RGB", pic.size, "white")
        bg.paste(pic, mask=pic.getchannel("A"))
        bg.save(buf, "JPEG", quality=a["quality"])
        return "jpg", buf.getvalue()
    pic.save(buf, "PNG")
    return _ocr(buf.getvalue(), recognize) if op == "ocr" else ("png", buf.getvalue())


def av(kind, op, a, paths, inputs):
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        args = []
        duration = 0
        for i, (path, data) in enumerate(zip(paths, inputs, strict=True)):
            ext = Path(path).suffix.lower()[1:]
            src = f"input{i}.{ext}"
            (root / src).write_bytes(data)
            opts = ["-protocol_whitelist", "file", "-f"]
            opts += ["mov", "-enable_drefs", "0", "-use_absolute_path", "0"] if ext in ("mp4", "m4a") else [ext]
            meta = json.loads(
                local_visual._run(
                    "ffprobe",
                    [
                        *opts,
                        "-show_entries",
                        "stream=codec_type,codec_name,width,height,sample_rate,channels:format=duration",
                        "-of",
                        "json",
                        src,
                    ],
                    root,
                )
            )
            streams = meta["streams"]
            duration += float(meta["format"]["duration"])
            if (
                not 0 < duration <= 300
                or len(streams) > 8
                or any(s.get("width", 0) * s.get("height", 0) > 8294400 for s in streams)
            ):
                raise ValueError
            stream = next(s for s in streams if s["codec_type"] == kind)
            if op == "info":
                return {**stream, "duration": duration}
            args.extend([*opts, "-i", src])
        if kind == "audio" or op == "audio":
            target = a.get("audio_format", "wav")
            if target not in {"wav", "mp3", "ogg", "flac"}:
                raise ValueError
            if op == "concat":
                chain = "".join(
                    f"[{i}:a:0]aformat=sample_rates=44100:channel_layouts=stereo,asetpts=PTS-STARTPTS[a{i}];"
                    for i in range(len(inputs))
                )
                args += [
                    "-filter_complex",
                    chain
                    + "".join(f"[a{i}]" for i in range(len(inputs)))
                    + f"concat=n={len(inputs)}:v=0:a=1[out]",
                    "-map",
                    "[out]",
                ]
            else:
                args += ["-map", "0:a:0"]
                if op == "trim":
                    args += ["-ss", str(a["seconds"]), "-t", str(a["duration"])]
                if op in ("volume", "denoise", "normalize"):
                    args += [
                        "-af",
                        {
                            "volume": f"volume={float(a.get('gain_db', 0))}dB",
                            "normalize": "loudnorm",
                            "denoise": "afftdn",
                        }[op],
                    ]
            args += ["-ar", "44100", "-ac", "2"]
        else:
            target = "mp4"
            if op == "concat":
                chain = "".join(
                    f"[{i}:v:0]scale=640:360:force_original_aspect_ratio=decrease,pad=640:360:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=24,setpts=PTS-STARTPTS[v{i}];"
                    for i in range(len(inputs))
                )
                args += [
                    "-filter_complex",
                    chain
                    + "".join(f"[v{i}]" for i in range(len(inputs)))
                    + f"concat=n={len(inputs)}:v=1:a=0[out]",
                    "-map",
                    "[out]",
                    "-an",
                ]
            else:
                args += ["-map", "0:v:0", "-map", "0:a:0?", "-c:a", "aac"]
                if op == "rotate":
                    args += ["-vf", {90: "transpose=1", 180: "hflip,vflip", 270: "transpose=2"}[a["angle"]]]
                elif op == "crop":
                    w, h, x, y = (int(a[k]) for k in ("width", "height", "x", "y"))
                    if x + w > stream["width"] or y + h > stream["height"] or any(v % 2 for v in (x, y, w, h)):
                        raise ValueError
                    args += ["-vf", f"crop={w}:{h}:{x}:{y}"]
                elif op == "speed":
                    speed = float(a["speed"])
                    args += ["-vf", f"setpts=(PTS-STARTPTS)/{speed}"]
                    if any(s["codec_type"] == "audio" for s in streams):
                        args += ["-af", f"atempo={speed}"]
            args += ["-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p"]
        output = root / ("output." + target)
        local_visual._run("ffmpeg", [*args, "-map_metadata", "-1", "-fs", "17000000", output.name], root)
        if output.stat().st_size > 16 * 1024**2:
            raise ValueError
        return target, output.read_bytes()

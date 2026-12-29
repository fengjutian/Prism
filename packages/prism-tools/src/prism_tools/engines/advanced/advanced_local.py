from functools import partial
from pathlib import Path

from prism_tools.engines.advanced import advanced_media, advanced_office, advanced_personal

_TYPES = {
    "word": "docx",
    "excel": "xlsx",
    "ppt": "pptx",
    "pdf": "pdf",
    "image": "png jpg jpeg webp",
    "video": "mp4",
    "audio": "wav mp3 ogg flac m4a",
    "mail": "eml",
    "calendar": "ics",
    "office_pdf": "docx pptx xlsx",
    "word_markdown": "docx",
    "markdown_word": "md markdown",
    "ppt_markdown": "pptx",
    "pdf_text": "pdf",
}


def process(kind, op, args, grant, *, recognize=None):
    """`recognize` 是宿主要注的 OCR 入口（宿主有自己的 OCR 配置时才用）。"""
    paths = list(args.get("files", args.get("paths", [args["path"]] if "path" in args else [])))
    inputs = []
    remaining = 32 * 1024**2
    for key in ("picture", "overlay"):
        if key in args:
            paths.append(args[key])
    for i, path in enumerate(paths):
        typ = "image" if i and "picture" in args else op if kind == "convert" else kind
        if typ != "file" and Path(path).suffix.lower()[1:] not in _TYPES[typ].split():
            raise ValueError
        body = grant(path)
        remaining -= len(body)
        if remaining < 0:
            raise ValueError
        inputs.append(body)
    if kind == "file":
        return advanced_office.files(op, args, paths, inputs)
    if kind in ("audio", "video"):
        return advanced_media.av(kind, op, args, paths, inputs)
    handlers = {
        "word": advanced_office.word,
        "ppt": advanced_office.ppt,
        "excel": advanced_office.excel,
        "convert": advanced_office.convert,
        "pdf": partial(advanced_media.pdf, recognize=recognize),
        "image": advanced_media.image,
        "diagram": advanced_personal.diagram,
        "mail": advanced_personal.mail,
        "calendar": advanced_personal.calendar,
    }
    return handlers[kind](op, args, inputs)

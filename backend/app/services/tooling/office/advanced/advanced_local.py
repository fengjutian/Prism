from pathlib import Path

from prism_tools.engines.advanced import advanced_office, advanced_personal

from app.services.tooling.office.advanced import advanced_media
from app.services.tooling.workspace.local_directory import read_local_bytes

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


def process(kind, op, args, grant, *, read=None):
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
        body = read(path) if read else read_local_bytes(path, grant_key=grant)
        remaining -= len(body)
        if remaining < 0:
            raise ValueError
        inputs.append(body)
    if kind == "file":
        return advanced_office.files(op, args, paths, inputs)
    if kind in ("audio", "video"):
        return advanced_media.av(kind, op, args, paths, inputs)
    return {
        "word": advanced_office.word,
        "ppt": advanced_office.ppt,
        "excel": advanced_office.excel,
        "convert": advanced_office.convert,
        "pdf": advanced_media.pdf,
        "image": advanced_media.image,
        "diagram": advanced_personal.diagram,
        "mail": advanced_personal.mail,
        "calendar": advanced_personal.calendar,
    }[kind](op, args, inputs)

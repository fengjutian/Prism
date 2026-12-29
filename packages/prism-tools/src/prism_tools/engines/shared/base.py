from pathlib import Path

from prism_tools.engines.local import local_office, local_visual


def process(name, args, grant):
    kind, op = name.split(".")
    paths = args.get("paths", [args["path"]] if "path" in args else [])
    inputs = []
    remaining = 32 * 1024**2
    extensions = {
        "word": (".docx",),
        "ppt": (".pptx",),
        "excel": (".xlsx",),
        "video": (".mp4",),
        "pdf": (".pdf",),
        "image": (".jpg", ".jpeg", ".png", ".webp"),
    }
    for path in paths:
        if Path(path).suffix.lower() not in extensions["image" if name == "pdf.images" else kind]:
            raise ValueError
        data = grant(path)
        remaining -= len(data)
        if remaining < 0:
            raise ValueError
        inputs.append(data)
    if kind == "image":
        return local_visual.image(op, args, inputs)
    if kind == "pdf":
        return local_visual.pdf(op, args, inputs)
    if kind == "video":
        return local_visual.video(op, args, inputs[0])
    handler = {"excel": local_office.excel, "word": local_office.word, "ppt": local_office.ppt}[kind]
    return handler(op, args, inputs[0] if inputs else None)

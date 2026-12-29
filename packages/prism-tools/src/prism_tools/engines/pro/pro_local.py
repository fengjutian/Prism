"""Grant-bound input collection and non-destructive file operations."""

import hashlib
import io
import json
from functools import partial
from pathlib import Path, PurePosixPath
from zipfile import ZipFile

from prism_tools.engines.local import local_zip
from prism_tools.engines.pro import pro_documents, pro_excel, pro_formats, pro_graph, pro_visual


def _manifest(files):
    return {k: hashlib.sha256(v).hexdigest() for k, v in files.items()}


def _snapshot(data):
    with ZipFile(io.BytesIO(data)) as z:
        items = local_zip._entries(z)
        expected = json.loads(z.read(items.pop("prism-manifest.json")))
        files = {k: z.read(v) for k, v in items.items()}
        if not files or _manifest(files) != expected:
            raise ValueError
        return files


def pack(files):
    return "zip", local_zip._pack(files)[0][1]


def _files(op, a, paths, data):
    if op == "restore":
        return pack(_snapshot(data[0]))
    files = dict(zip(paths, data[: len(paths)], strict=True))
    if op == "tree":
        tree = {}
        for key in files:
            node = tree
            for part in PurePosixPath(key).parts:
                node = node.setdefault(part, {})
        return {"tree": tree}
    if op in ("find_large", "find_empty"):
        return {
            "matches": [
                {"path": k, "bytes": len(v)}
                for k, v in files.items()
                if (len(v) >= a["threshold"] if op == "find_large" else not v)
            ]
        }
    if op in ("manifest", "snapshot"):
        body = json.dumps(_manifest(files), ensure_ascii=False, indent=2).encode()
        if op == "manifest":
            return "json", body
        if "prism-manifest.json" in files or len(files) > 199:
            raise ValueError
        return pack({**files, "prism-manifest.json": body})
    if op in ("sync_plan", "incremental"):
        base = _snapshot(data[-1])
        changed = [k for k, v in files.items() if k in base and base[k] != v]
        added = sorted(files.keys() - base.keys())
        if op == "sync_plan":
            return {"added": added, "modified": changed, "missing": sorted(base.keys() - files.keys())}
        return pack({k: files[k] for k in added + changed})
    if op == "concat_text":
        return "txt", "\n\n".join(f"## {k}\n{v.decode('utf-8-sig')}" for k, v in files.items()).encode()
    result = {}
    remaining = 32 * 1024**2
    for i, (k, v) in enumerate(files.items(), 1):
        path = PurePosixPath(k)
        if op == "sequence":
            if "/" in a["prefix"] or "\\" in a["prefix"]:
                raise ValueError
            k = f"{a['prefix']}{i:04d}{path.suffix}"
        elif op == "flatten":
            k = path.name
        elif op == "replace_batch":
            v.decode("utf8")
            old, new = a["old"].encode(), a["new"].encode()
            if not old or len(v) + v.count(old) * (len(new) - len(old)) > remaining:
                raise ValueError
            v = v.replace(old, new)
        else:
            raise ValueError
        remaining -= len(v)
        if k in result:
            raise ValueError
        result[k] = v
    return pack(result)


_TYPES = {
    "pdf": "pdf",
    "word": "docx",
    "ppt": "pptx",
    "excel": "xlsx",
    "image": "png jpg jpeg webp",
    "ocr": "png jpg jpeg webp",
    "visio": "vsdx",
    "markdown": "md markdown",
    "html": "html htm",
    "epub": "epub",
    "text": "txt",
    "odt": "odt",
    "csv": "csv",
}


def process(kind, op, a, grant, *, detect=None):
    """`detect` 是宿主要注的 OCR 块识别入口（宿主有自己的 OCR 配置时才用）。"""
    paths = a.get("files", a.get("paths", [a["path"]] if "path" in a else []))
    data = []
    budget = 32 * 1024**2
    source = op.split("_")[0] if kind == "convert" else kind
    for path in [*paths, *([a["baseline"]] if "baseline" in a else [])]:
        history = kind == "ppt" and op == "rollback" and Path(path).suffix.lower() == ".zip"
        if kind != "file" and not history and Path(path).suffix.lower()[1:] not in _TYPES[source].split():
            raise ValueError
        body = grant(path)
        budget -= len(body)
        if budget < 0:
            raise ValueError
        data.append(body)
    if kind == "file":
        return _files(op, a, paths, data)
    if kind == "ppt" and op == "redesign":
        return pro_documents.ppt(op, a, data, read_image=grant)
    return {
        "word": pro_documents.word,
        "ppt": pro_documents.ppt,
        "excel": pro_excel.excel,
        "pdf": pro_visual.pdf,
        "image": pro_visual.image,
        "ocr": partial(pro_visual.recognize, detect=detect),
        "convert": pro_formats.convert,
        "diagram": pro_graph.diagram,
        "visio": pro_graph.visio,
    }[kind](op, a, data)

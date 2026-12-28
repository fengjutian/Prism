"""Grant-bound input collection and non-destructive file operations."""

import hashlib
import io
import json
from pathlib import Path, PurePosixPath
from zipfile import ZipFile

from app.core.errors import AppError, ErrorCode
from app.services.tooling.workspace.local_directory import read_local_bytes

from . import local_zip, native_visio, pro_documents, pro_excel, pro_formats, pro_graph, pro_visual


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


def process(kind, op, a, grant):
    paths = a.get("files", a.get("paths", [a["path"]] if "path" in a else []))
    data = []
    budget = 32 * 1024**2
    source = op.split("_")[0] if kind == "convert" else kind
    for path in [*paths, *([a["baseline"]] if "baseline" in a else [])]:
        if kind != "file" and Path(path).suffix.lower()[1:] not in _TYPES[source].split():
            raise ValueError
        body = read_local_bytes(path, grant_key=grant)
        budget -= len(body)
        if budget < 0:
            raise ValueError
        data.append(body)
    if kind == "file":
        return _files(op, a, paths, data)
    if kind == "visio" and op == "create_native_flow":
        return _native_create(a["flow"])
    if kind == "visio" and op == "create_native_flow_pages":
        return _native_create_pages(a["pages"])
    if kind == "visio" and op == "flow_patch":
        return _patch_flow(a["patch"], data[0])
    return {
        "word": pro_documents.word,
        "ppt": pro_documents.ppt,
        "excel": pro_excel.excel,
        "pdf": pro_visual.pdf,
        "image": pro_visual.image,
        "ocr": pro_visual.recognize,
        "convert": pro_formats.convert,
        "diagram": pro_graph.diagram,
        "visio": pro_graph.visio,
    }[kind](op, a, data)


def _native_create(flow):
    try:
        return native_visio.create_flow(flow)
    except native_visio.VisioUnavailable:
        return pro_graph.visio("create_flow", {"flow": flow}, [])
    except ValueError as exc:
        raise AppError(ErrorCode.VALIDATION_ERROR, str(exc), status_code=422) from exc


def _native_create_pages(pages):
    try:
        return native_visio.create_flow_pages(pages)
    except native_visio.VisioUnavailable:
        if len(pages) == 1:
            return pro_graph.visio("create_flow", {"flow": pages[0]}, [])
        raise AppError(
            ErrorCode.TOOL_EXECUTION_FAILED,
            "生成原生多页 Visio 文件需要安装 Microsoft Visio；可改用 visio.create_flow 生成单页文件。",
            status_code=422,
        ) from None
    except ValueError as exc:
        raise AppError(ErrorCode.VALIDATION_ERROR, str(exc), status_code=422) from exc


def _patch_flow(patch, body):
    flow = pro_graph.visio("flow_read", {}, [body])
    if not isinstance(flow, dict):
        raise AppError(ErrorCode.VALIDATION_ERROR, "无法读取流程图结构", status_code=422)
    if "pages" in flow:
        raise AppError(ErrorCode.VALIDATION_ERROR, "多页 flow 暂不支持增量修改", status_code=422)
    try:
        updated = pro_graph.patch_flow(flow, patch)
    except ValueError as exc:
        raise AppError(ErrorCode.VALIDATION_ERROR, str(exc), status_code=422) from exc
    result = pro_graph._validate_flow(updated)
    if not result["valid"]:
        raise AppError(ErrorCode.VALIDATION_ERROR, "；".join(result["errors"]), status_code=422)
    if native_visio.is_native(body) and native_visio.available():
        try:
            return native_visio.create_flow(updated)
        except native_visio.VisioUnavailable:
            pass
    return pro_graph.visio("create_flow", {"flow": updated}, [])

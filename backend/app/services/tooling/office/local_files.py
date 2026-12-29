"""Authorized relative inputs and artifact-only outputs for desktop tools."""

from __future__ import annotations

import asyncio
import hashlib
import tempfile
from pathlib import Path

from prism_tools import execution as prism_execution
from prism_tools import extensions as prism_extensions

from app.core.errors import AppError, ErrorCode
from app.services.artifacts.service import ArtifactStore, CollectedArtifact
from app.services.tooling import (
    api_examples,
    api_lab,
    developer_catalog,
    developer_local,
    quality_catalog,
    site_review,
    workflow_review,
)
from app.services.tooling.office import (
    advanced_catalog,
    advanced_local,
    local_data,
    local_office,
    local_visual,
    local_zip,
    pro_catalog,
    pro_local,
)
from app.services.tooling.workspace.local_directory import read_local_bytes


def process(name, args, grant):
    if name in prism_extensions.TOOLS:
        result = prism_execution.execute(
            name,
            args,
            read_bytes=lambda path: read_local_bytes(path, grant_key=grant),
            repository=None,
            secret=None,
        )
        return {"items": result} if isinstance(result, list) else result
    if name in quality_catalog.TOOLS:
        prefix, op = name.split(".")
        return (site_review if prefix == "site" else workflow_review).process(op, args, grant)
    if name in api_examples.TOOLS:
        return api_lab.execute(None, grant, name, args)
    if name in developer_catalog.LOCAL:
        return developer_local.process(name, args, grant)
    kind, op = name.split(".")
    if name in pro_catalog.TOOLS:
        return pro_local.process(kind, op, args, grant)
    if name in advanced_catalog.TOOLS:
        return advanced_local.process(kind, op, args, grant)
    if kind == "file":
        return local_data.inspect_files(op, args, grant)
    if kind == "data":
        return local_data.transform(op, args, grant)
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
        data = read_local_bytes(path, grant_key=grant)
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


def _ppt_inputs(db, args):
    """Resolve explicit artifact references with the same ACLs as office.exec."""
    refs = [*args.get("paths", []), args.get("path", "")]
    refs.extend(args.get("data", {}).get("images", {}).values())
    refs.append(args.get("data", {}).get("illustration", {}).get("image", ""))
    paths = {}
    for ref in refs:
        if not ref.startswith("artifact:"):
            continue
        artifact_id, _, ext = ref.removeprefix("artifact:").rpartition(".")
        if not artifact_id or ext.lower() not in {"pptx", "png", "jpeg", "jpg", "webp", "zip"}:
            raise ValueError
        path = ArtifactStore(db).resolve_input(artifact_id)
        if path is None or path.stat().st_size > 16 * 1024**2:
            raise ValueError
        paths[ref] = path
    return paths


async def execute(db, invocation_id, run_id, name, args, grant):
    if name.startswith(("zip.", "tar.", "gzip.", "archive7z.", "rar.", "zip_aes.")):
        return await local_zip.execute(db, invocation_id, run_id, name, args, grant)
    try:
        if name in {"ppt.redesign", "ppt.review", "ppt.versions", "ppt.rollback"}:
            inputs = _ppt_inputs(db, args)
            task = asyncio.to_thread(pro_local.process, "ppt", name.split(".")[1], args, grant, inputs=inputs)
        else:
            task = asyncio.to_thread(process, name, args, grant)
        result = await asyncio.wait_for(task, timeout=85)
        if isinstance(result, dict):
            return result
        ext, body = result
        if not 0 < len(body) <= 16 * 1024**2:
            raise ValueError
    except AppError:
        raise
    except FileNotFoundError as exc:
        raise AppError(
            ErrorCode.TOOL_EXECUTION_FAILED, "请检查输入文件及 FFmpeg、FFprobe 是否可用。", status_code=422
        ) from exc
    except Exception as exc:
        raise AppError(
            ErrorCode.TOOL_EXECUTION_FAILED, "处理失败，请检查文件格式、大小、页码或操作参数。", status_code=422
        ) from exc
    with tempfile.TemporaryDirectory() as folder:
        filename = name.replace(".", "-") + "." + ext
        source = Path(folder) / filename
        source.write_bytes(body)
        rows = ArtifactStore(db).persist(
            invocation_id=invocation_id,
            run_id=run_id,
            tool_name=name,
            artifacts=[CollectedArtifact(filename, source, len(body), hashlib.sha256(body).hexdigest())],
        )
    if not rows:
        raise AppError(ErrorCode.TOOL_EXECUTION_FAILED, "文件未能保存到产物中心", status_code=422)
    return {"artifact_id": rows[0].id, "filename": filename, "size": len(body)}

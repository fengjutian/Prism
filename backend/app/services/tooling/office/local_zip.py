"""ZIP operations on authorized bytes; never extract archive paths on the host."""

from __future__ import annotations

import asyncio
import hashlib
import io
import stat
import tempfile
import unicodedata
import zipfile
from pathlib import Path, PureWindowsPath

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.services.artifacts.service import ArtifactStore, CollectedArtifact
from app.services.storage.keys import safe_relative_path
from app.services.tooling.workspace.local_directory import read_local_bytes

_LIMIT = 16 * 1024**2


def _validate(names):
    seen = set()
    for name in names:
        if safe_relative_path(name) != name or "\\" in name or any(ch in '<>:"|?*' or ord(ch) < 32 for ch in name):
            raise ValueError
        if any(p.endswith((" ", ".")) or PureWindowsPath(p).is_reserved() for p in name.split("/")):
            raise ValueError
        key = unicodedata.normalize("NFC", name).casefold()
        if key in seen or any(key.startswith(s + "/") or s.startswith(key + "/") for s in seen):
            raise ValueError
        seen.add(key)


def _entries(z):
    if len(z.infolist()) > 200:
        raise ValueError
    files = {}
    names = []
    size = 0
    for item in z.infolist():
        if (
            item.orig_filename != item.filename
            or item.flag_bits & 1
            or item.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
        ):
            raise ValueError
        mode = stat.S_IFMT(item.external_attr >> 16)
        if item.is_dir():
            if mode not in (0, stat.S_IFDIR) or item.file_size:
                raise ValueError
            _validate([item.filename[:-1]])
            continue
        if mode not in (0, stat.S_IFREG):
            raise ValueError
        size += item.file_size
        if item.file_size > _LIMIT or size > 2 * _LIMIT:
            raise ValueError
        names.append(item.filename)
        files[item.filename] = item
    _validate(names)
    return files


def _pack(files):
    if len(files) > 200 or sum(map(len, files.values())) > 2 * _LIMIT:
        raise ValueError
    _validate(files)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    if buf.tell() > _LIMIT:
        raise ValueError
    return [("archive.zip", buf.getvalue())]


def _append(files, paths, grant):
    _validate([*files, *paths])
    size = sum(map(len, files.values()))
    for path in paths:
        data = read_local_bytes(path, grant_key=grant)
        size += len(data)
        if size > 2 * _LIMIT:
            raise ValueError
        files[path] = data
    return _pack(files)


def process(name, args, grant):
    if name == "zip.create":
        return _append({}, args["files"], grant)
    if not args["path"].lower().endswith(".zip"):
        raise ValueError
    data = read_local_bytes(args["path"], grant_key=grant)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        files = _entries(z)
        if name == "zip.list":
            return {
                "items": [
                    {"name": key, "size": v.file_size, "compressed": v.compress_size} for key, v in files.items()
                ]
            }
        if name == "zip.verify":
            for item in files.values():
                z.read(item)
            return {"ok": True, "files": len(files)}
        if name == "zip.read_text":
            text = z.read(files[args["member"]]).decode("utf-8-sig")
            if "\0" in text:
                raise ValueError
            return {"text": text[:16000], "truncated": len(text) > 16000}
        if name == "zip.extract":
            selected = args.get("members", list(files))
            if not 1 <= len(selected) <= 50 or len(set(selected)) != len(selected):
                raise ValueError
            return [(key, z.read(files[key])) for key in selected]
        if name == "zip.remove":
            removed = set(args["members"])
            if not removed.issubset(files):
                raise ValueError
            return _pack({key: z.read(v) for key, v in files.items() if key not in removed})
        if name == "zip.add":
            return _append({key: z.read(v) for key, v in files.items()}, args["files"], grant)
    raise ValueError


async def execute(db, invocation_id, run_id, name, args, grant):
    try:
        result = await asyncio.wait_for(asyncio.to_thread(process, name, args, grant), timeout=85)
        if isinstance(result, dict):
            return result
        if sum(len(body) for _, body in result) > settings.executor_max_total_artifact_bytes:
            raise ValueError
        if settings.executor_max_artifact_bytes and any(
            len(body) > settings.executor_max_artifact_bytes for _, body in result
        ):
            raise ValueError
    except AppError:
        raise
    except Exception as exc:
        raise AppError(
            ErrorCode.TOOL_EXECUTION_FAILED,
            "ZIP 操作失败，请检查成员名称、格式、完整性和大小限制。",
            status_code=422,
        ) from exc
    with tempfile.TemporaryDirectory() as folder:
        outputs = []
        for index, (key, body) in enumerate(result):
            source = Path(folder) / str(index)
            source.write_bytes(body)
            outputs.append(CollectedArtifact(key, source, len(body), hashlib.sha256(body).hexdigest()))
        rows = ArtifactStore(db).persist(
            invocation_id=invocation_id, run_id=run_id, tool_name=name, artifacts=outputs
        )
    if len(rows) != len(outputs):
        raise AppError(ErrorCode.TOOL_EXECUTION_FAILED, "文件未能保存到产物中心", status_code=422)
    items = [
        {"artifact_id": row.id, "filename": row.path, "size": item.size}
        for row, item in zip(rows, outputs, strict=True)
    ]
    return items[0] if name != "zip.extract" else {"items": items}

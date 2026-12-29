"""Archive operations on authorized bytes; never extract member paths on the host.

实现见 `prism_tools.engines.local.local_zip`——压缩包的读写与成员名校验只有
一份，在 prism-tools 里。这里保留的是宿主特有的两件事：按授权键读字节，
以及把解出来的文件落进产物中心。
"""

from __future__ import annotations

import asyncio
import hashlib
import tempfile
from pathlib import Path

from prism_tools.engines.local import local_zip as _engine

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.services.artifacts.service import ArtifactStore, CollectedArtifact
from app.services.tooling.office._prism import reader
from app.services.tooling.office.local import secure_archive

#: 引擎里的纯函数，别处直接用（site_review / pro_local 要 _pack / _entries）。
_entries = _engine._entries
_pack = _engine._pack
_validate = _engine._validate


async def execute(db, invocation_id, run_id, name, args, grant):
    read = reader(grant)
    try:
        handler = _engine.process
        if name.startswith("gzip."):
            handler = _engine._gzip_file
        elif name.startswith("tar.") or name == "zip.to_tar":
            handler = _engine._tar_operation
        if name.partition(".")[0] in secure_archive.FORMATS:
            result = await asyncio.wait_for(
                asyncio.to_thread(secure_archive.process, name, args, grant, _validate), timeout=85
            )
        else:
            result = await asyncio.wait_for(asyncio.to_thread(handler, name, args, read), timeout=85)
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
            "压缩包操作失败，请检查成员名称、格式、完整性和大小限制。",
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
    return {"items": items} if name.endswith(".extract") else items[0]

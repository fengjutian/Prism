"""Team jobs on the existing agent loop, and private project checkpoints."""

import asyncio
import base64
import hashlib
import logging
import os
import stat
from contextvars import ContextVar

from app.core.errors import AppError, ErrorCode
from app.core.tenancy import current_tenant
from app.db.session import SessionLocal
from app.models.entities import TeamProfile

launching: ContextVar[asyncio.Future | None] = ContextVar("team_launch", default=None)
jobs: dict[str, asyncio.Task] = {}
MAX_PROJECT = 32 * 1024 * 1024


def team_profile(db, team_id, key_id):
    owner = hashlib.sha256(f"{current_tenant()}:{team_id}:{key_id}".encode()).hexdigest()
    return db.get(TeamProfile, owner) or TeamProfile(id=owner, team_id=team_id, memory="", workspace="managed")


async def launch_team(session_id, ready, invoke, *args):
    token = launching.set(ready)
    try:
        with SessionLocal() as db:
            result = await invoke(*args, db=db)
            if not ready.done():
                ready.set_result(result.run_id)
    except Exception as exc:
        if not ready.done():
            ready.set_exception(exc)
        else:
            logging.getLogger(__name__).exception("Team run failed for %s", session_id)
    finally:
        launching.reset(token)
        jobs.pop(session_id, None)
        if not ready.done():
            ready.cancel()


def project_snapshot(root):
    """Capture regular files after the offline container has stopped. Never follow links."""
    from app.services.tooling.workspace.managed import _path

    files = {}
    total = 0
    pending = [root]
    entries = 0
    while pending:
        folder = pending.pop()
        info = folder.lstat()
        if not stat.S_ISDIR(info.st_mode) or folder.resolve(strict=True) != folder.absolute():
            raise AppError(ErrorCode.VALIDATION_ERROR, "项目目录不安全，未保存快照", status_code=422)
        with os.scandir(folder) as items:
            for item in items:
                entries += 1
                if entries > 4096:
                    raise AppError(ErrorCode.VALIDATION_ERROR, "项目超过 4096 项，未保存快照", status_code=422)
                path = folder / item.name
                # Windows DirEntry.stat() does not populate st_nlink.
                info = path.lstat()
                if getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                    raise AppError(ErrorCode.VALIDATION_ERROR, "项目包含重解析点，未保存快照", status_code=422)
                if stat.S_ISDIR(info.st_mode):
                    pending.append(path)
                    continue
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise AppError(
                        ErrorCode.VALIDATION_ERROR, "项目包含链接或特殊文件，未保存快照", status_code=422
                    )
                total += info.st_size
                if total > MAX_PROJECT:
                    raise AppError(ErrorCode.VALIDATION_ERROR, "项目超过 32 MiB，未保存快照", status_code=422)
                name = _path(path.relative_to(root).as_posix())
                files[name] = base64.b64encode(path.read_bytes()).decode()
    return files


def restore_project(files):
    from app.services.tooling.workspace.managed import _path

    return {_path(name): base64.b64decode(data, validate=True) for name, data in files.items()}

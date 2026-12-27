"""Code Mode 审批快照的外部存储。

默认快照以 base64 存在 ``runs.code_mode_state`` 里；把 ``CODE_MODE_SNAPSHOT_BACKEND``
设为 ``storage`` 后，快照字节写到现有的存储后端（local / webdav / s3），run 行只保留
``snapshot_key``、SHA-256、HMAC 和 Monty 版本。完整性校验仍在读取快照后由
``code_mode.resume_code_mode`` 执行。
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import logging
from typing import Any

from app.core.config import settings
from app.services.storage.registry import get_storage_backend

logger = logging.getLogger(__name__)

PREFIX = "code-mode-snapshots"


def storage_enabled() -> bool:
    return (settings.code_mode_snapshot_backend or "db").strip().lower() == "storage"


async def save_snapshot(run_id: str, call_id: str, data: bytes) -> str:
    """写入存储后端，返回 key。"""
    key = f"{PREFIX}/{run_id}/{call_id}.bin"
    backend = get_storage_backend()
    await asyncio.to_thread(backend.write_bytes, key, data)
    return key


async def consume_snapshot(code_state: dict[str, Any]) -> bytes:
    """读出并删除外部快照；旧格式（内联 base64）直接解码。"""
    key = str(code_state.get("snapshot_key") or "")
    if key:
        backend = get_storage_backend()
        data = await asyncio.to_thread(backend.read_bytes, key)
        with contextlib.suppress(Exception):
            await asyncio.to_thread(backend.delete, key)
        return data
    raw = code_state.get("snapshot")
    if not isinstance(raw, str) or not raw:
        raise RuntimeError("Code Mode 快照缺失")
    return base64.b64decode(raw)


def release_snapshot(code_state: dict[str, Any] | None) -> None:
    """运行失败/取消时尽力清掉外部快照；清理失败只记日志，不掩盖原始错误。"""
    if not isinstance(code_state, dict):
        return
    key = str(code_state.get("snapshot_key") or "")
    if not key:
        return
    try:
        get_storage_backend().delete(key)
    except Exception:
        logger.warning("failed to delete code mode snapshot", exc_info=True)

"""内置工具 ``send_file_to_user``：把平台产物交付给用户。

移植自 octop-harness 的同名工具。原实现从 Agent 工作区读文件并返回一个多模态
媒体块；我们没有「Agent 工作区」，但**有产物中心**（`tool_artifacts`），
所以这里以 ``artifact_id`` 为入口：

- 产物是平台已经登记过、带租户隔离与级别继承的实体，不需要重新做路径沙箱；
- 二进制（截图、docx、xlsx）本来就在产物里，`local_directory` 只认 UTF-8 文本，
  走它反而发不了图片；
- 返回里带 ``download_url``，模型把它写进回复即可点击——**不需要前端改动**。
  原生媒体块（聊天里直接渲染缩略图）是后续项，见 tool-expansion-plan.md §6.2。
"""

from __future__ import annotations

import logging
import mimetypes
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.models.entities import ToolArtifact, ToolDefinition
from app.services.artifacts.service import can_read_artifact

logger = logging.getLogger(__name__)

DELIVER_TOOL = "send_file_to_user"

DELIVER_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "artifact_id": {
            "type": "string",
            "minLength": 1,
            "maxLength": 64,
            "description": "产物 id（上一步工具结果里的 artifacts[].artifact_id）",
        },
        "note": {
            "type": "string",
            "maxLength": 200,
            "description": "可选：随文件说明一句话",
        },
    },
    "required": ["artifact_id"],
    "additionalProperties": False,
}

DELIVER_DESCRIPTION = (
    "把一份已经生成的产物交付给用户（截图、文档、表格、压缩包等）。"
    "返回可下载链接；在回复里把 download_url 原样写成 Markdown 链接。"
)


def _kind(media_type: str) -> str:
    if media_type.startswith("image/"):
        return "image"
    if media_type.startswith("audio/"):
        return "audio"
    if media_type.startswith("video/"):
        return "video"
    return "file"


def run_deliver_tool(db: Session, arguments: dict[str, Any]) -> dict[str, Any]:
    artifact_id = str(arguments.get("artifact_id") or "").strip()
    if not artifact_id:
        raise AppError(ErrorCode.VALIDATION_ERROR, "artifact_id 不能为空", status_code=422)

    artifact = db.get(ToolArtifact, artifact_id)
    if artifact is None or not can_read_artifact(db, artifact):
        raise AppError(
            ErrorCode.NOT_FOUND,
            "产物不存在或无权访问",
            status_code=404,
            details={"artifact_id": artifact_id},
        )

    filename = Path(artifact.path).name or artifact.path
    media_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    note = str(arguments.get("note") or "").strip()[:200]
    return {
        "type": _kind(media_type),
        "artifact_id": artifact.id,
        "filename": filename,
        "media_type": media_type,
        "size": artifact.size_bytes,
        "download_url": f"/api/v1/artifacts/{artifact.id}/download",
        "note": note,
        "hint": (
            "把 download_url 原样放进回复的 Markdown 链接里，例如 [下载报告](…)。"
            "不要改写地址、不要声称文件已发到邮箱或 IM。"
        ),
    }


def ensure_deliver_tool(db: Session) -> list[str]:
    """注册 ``send_file_to_user``；已存在就不动。"""
    if db.scalar(select(ToolDefinition.id).where(ToolDefinition.name == DELIVER_TOOL)):
        return []
    db.add(
        ToolDefinition(
            name=DELIVER_TOOL,
            description=DELIVER_DESCRIPTION,
            input_schema=DELIVER_SCHEMA,
            execution_type="builtin",
            enabled=True,
            read_only=False,
            timeout_seconds=10.0,
        )
    )
    db.flush()
    logger.info("已注册内置工具", extra={"fields": {"tools": [DELIVER_TOOL]}})
    return [DELIVER_TOOL]

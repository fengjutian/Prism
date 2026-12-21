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

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.tenancy import DEFAULT_TENANT, current_tenant
from app.models.entities import ToolArtifact, ToolDefinition
from app.services.artifacts.service import can_read_artifact

logger = logging.getLogger(__name__)

DELIVER_TOOL = "send_file_to_user"
# 交付的反向操作：把「本会话生成过哪些文件」列出来，找回 artifact_id。
FILES_TOOL = "artifact.files"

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


FILES_DESCRIPTION = (
    "列出本会话生成过的产物（截图、文档、表格、压缩包等），带 artifact_id 与下载地址。"
    "交付文件前先在这里找 id，不要凭记忆猜 artifact_id。"
)

FILES_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "limit": {"type": "integer", "minimum": 1, "maximum": 50},
    },
    "additionalProperties": False,
}

FILES_DEFAULT_LIMIT = 20


def desktop_artifact_directory() -> str | None:
    if current_tenant() != DEFAULT_TENANT or not settings.local_directory_config_file:
        return None
    return str(settings.artifact_dir) if settings.storage_backend == "local" else None


def run_files_tool(db: Session, arguments: dict[str, Any], *, conversation_id: str | None) -> dict[str, Any]:
    """列出本会话的产物。

    与 `artifact.list`（列**被旁路的工具结果**）不是一回事：这里列的是
    `tool_artifacts` 里登记过的**文件**——`send_file_to_user` 需要的就是这些 id。
    没有这个工具时，模型只能从上一步结果里捡 id，结果被上下文裁掉就交付不了。
    """
    if not conversation_id:
        return {
            "count": 0,
            "artifacts": [],
            "hint": "当前运行没有会话，产物按会话归档，因此列不出来。",
        }

    from app.models.entities import Run

    try:
        limit = int(arguments.get("limit") or FILES_DEFAULT_LIMIT)
    except (TypeError, ValueError):
        limit = FILES_DEFAULT_LIMIT
    limit = max(1, min(limit, 50))

    rows = db.scalars(
        select(ToolArtifact)
        .join(Run, (Run.id == ToolArtifact.run_id) & (Run.tenant_id == ToolArtifact.tenant_id))
        .where(Run.conversation_id == conversation_id)
        .order_by(ToolArtifact.created_at.desc())
        .limit(limit + 1)
    ).all()
    truncated = len(rows) > limit

    items = []
    for artifact in rows[:limit]:
        if not can_read_artifact(db, artifact):
            continue
        filename = Path(artifact.path).name or artifact.path
        media_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
        items.append(
            {
                "artifact_id": artifact.id,
                "filename": filename,
                "type": _kind(media_type),
                "media_type": media_type,
                "size": artifact.size_bytes,
                "tool_name": artifact.tool_name,
                "download_url": f"/api/v1/artifacts/{artifact.id}/download",
            }
        )

    directory = desktop_artifact_directory()
    return {
        **({"default_artifact_directory": directory, "scope": "conversation"} if directory else {}),
        "count": len(items),
        "truncated": truncated,
        "artifacts": items,
        "hint": (
            "交付时把 artifact_id 传给 send_file_to_user；只在回复里提文件用途，不要说已经发送。"
            if items
            else "本会话暂无可见产物，不要凭记忆编 artifact_id。"
            "空列表不代表没有默认产物目录，也不能据此判断本地工作目录权限。"
        ),
    }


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
    """注册 ``send_file_to_user`` 与 ``artifact.files``；已存在就不动。"""
    registered: list[str] = []
    for name, description, schema in (
        (DELIVER_TOOL, DELIVER_DESCRIPTION, DELIVER_SCHEMA),
        (FILES_TOOL, FILES_DESCRIPTION, FILES_SCHEMA),
    ):
        if db.scalar(select(ToolDefinition.id).where(ToolDefinition.name == name)):
            continue
        db.add(
            ToolDefinition(
                name=name,
                description=description,
                input_schema=schema,
                execution_type="builtin",
                enabled=True,
                # artifact.files 只读：Ask / Plan 模式下也该可见
                read_only=name == FILES_TOOL,
                timeout_seconds=10.0,
            )
        )
        registered.append(name)
    if registered:
        db.flush()
        logger.info("已注册内置工具", extra={"fields": {"tools": registered}})
    return registered

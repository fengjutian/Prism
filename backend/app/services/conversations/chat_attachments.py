"""Extract text from attachments before starting a chat run."""

import asyncio
import base64
import binascii
import hashlib
import json
import logging
import mimetypes
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.models.entities import MessageAttachment, Run, ToolArtifact
from app.schemas.dto import CHAT_ATTACHMENT_MAX_BYTES, MESSAGE_MAX_CHARS, MessageCreate
from app.services.artifacts.service import artifact_storage_key, can_read_artifact
from app.services.conversations import attachment_originals
from app.services.governance import guardrails, sensitivity
from app.services.knowledge_base.parsing import (
    extract_text,
    is_supported_filename,
    unsupported_type_error,
)
from app.services.storage import get_storage_backend
from app.services.storage.binary_guard import assert_text_readable

_MAX_ATTACHMENT_CHARS = 12000
_IMAGE_TYPES = {
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "webp": "image/webp",
}
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PreparedAttachment:
    """一个待落库的附件：解析文本 + 原始字节（原件保留用）。"""

    filename: str
    data: bytes
    text: str = ""
    chars: int = 0
    content_type: str = ""


@dataclass(frozen=True)
class PreparedMessage:
    content: str
    image_urls: tuple[str, ...] = ()
    attachments: tuple[PreparedAttachment, ...] = ()


def _image_type(data: bytes) -> str | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    return None


async def prepare_message_content(
    payload: MessageCreate,
    *,
    db: Session | None = None,
    conversation_id: str | None = None,
) -> PreparedMessage:
    references = []
    if payload.artifact_ids:
        assert db is not None and conversation_id is not None
        ids = list(dict.fromkeys(payload.artifact_ids))
        artifacts = {
            item.id: item
            for item in db.scalars(
                select(ToolArtifact)
                .join(Run, (Run.id == ToolArtifact.run_id) & (Run.tenant_id == ToolArtifact.tenant_id))
                .where(Run.conversation_id == conversation_id, ToolArtifact.id.in_(ids))
            )
        }
        if len(artifacts) != len(ids) or any(
            not can_read_artifact(db, artifact) for artifact in artifacts.values()
        ):
            raise AppError(ErrorCode.ARTIFACT_NOT_FOUND, "会话产物不存在", status_code=404)
        references = [{"artifact_id": item_id, "path": artifacts[item_id].path} for item_id in ids]
    prepared = (
        await asyncio.to_thread(_extract_message_content, payload)
        if payload.attachments
        else PreparedMessage(payload.content)
    )
    # 数据面审核（FR-5）：附件解析出的文本在进入上下文前过一遍。
    # 级别取「当前运行级别」与租户默认的较严者：附件是**新数据**，
    # 不能因为会话还没建立就按公开处理。
    if db is not None and prepared.content:
        level = sensitivity.max_level(sensitivity.run_level(), sensitivity.default_level())
        guard = guardrails.check_surface(db, prepared.content, "attachment", level=level)
        if guard.blocked:
            # 命中事件要单独提交：随后抛 400，未提交的事件会随回滚一起消失。
            db.commit()
            raise AppError(
                ErrorCode.GUARDRAIL_BLOCKED,
                "附件内容被内容审核拦截",
                status_code=400,
                details={"surface": "attachment"},
            )
        if guard.action == "redact":
            prepared = PreparedMessage(guard.text, prepared.image_urls, prepared.attachments)
    if not references:
        return prepared
    content = (
        f"{prepared.content}\n\nSelected conversation artifacts (use artifact_id in "
        f"the matching executor tool input when needed):\n{json.dumps(references, ensure_ascii=False)}"
    ).lstrip()
    if len(content) > MESSAGE_MAX_CHARS:
        raise AppError(ErrorCode.VALIDATION_ERROR, "消息与附件合计超过 30,000 字符", status_code=422)
    return PreparedMessage(content, prepared.image_urls, prepared.attachments)


def _extract_message_content(payload: MessageCreate) -> PreparedMessage:
    remaining = _MAX_ATTACHMENT_CHARS
    blocks: list[str] = []
    image_urls: list[str] = []
    prepared_attachments: list[PreparedAttachment] = []
    for attachment in payload.attachments:
        filename = attachment.filename.replace("\\", "/").rsplit("/", 1)[-1]
        if not filename or not filename.isprintable():
            raise AppError(ErrorCode.VALIDATION_ERROR, "附件文件名无效", status_code=422)
        try:
            data = base64.b64decode(attachment.data_base64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise AppError(ErrorCode.VALIDATION_ERROR, "附件编码无效", status_code=422) from exc
        if len(data) > CHAT_ATTACHMENT_MAX_BYTES:
            raise AppError(ErrorCode.VALIDATION_ERROR, "附件超过 1 MiB", status_code=413)

        image_type = _IMAGE_TYPES.get(filename.rsplit(".", 1)[-1].lower()) if "." in filename else None
        if image_type:
            if _image_type(data) != image_type:
                raise AppError(ErrorCode.VALIDATION_ERROR, "图片格式与文件扩展名不符", status_code=415)
            image_urls.append(f"data:{image_type};base64,{attachment.data_base64}")
            blocks.append(f"[Image: {filename}]")
            prepared_attachments.append(
                PreparedAttachment(
                    filename=filename,
                    data=data,
                    content_type=image_type,
                )
            )
            continue

        if not is_supported_filename(filename):
            if not attachment_originals.enabled():
                raise unsupported_type_error(filename)
            # 非文本/图片附件不解析内容；保留原件并在消息里占位，避免把二进制
            # 当文本塞进上下文。下载仍走会话附件的原件接口。
            content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
            blocks.append(
                f"[Attachment: {filename}]\n[Binary attachment; original retained]\n[/Attachment]"
            )
            prepared_attachments.append(
                PreparedAttachment(
                    filename=filename,
                    data=data,
                    content_type=content_type,
                )
            )
            continue

        # 文本附件的二进制守卫：名为 .txt 的二进制附件不能被 latin-1
        # 兜底解成乱码再写进消息内容。图片附件走上面的视觉分支
        # （_image_type → data URL），不会到这里，不会被这道闸误伤。
        assert_text_readable(data, filename)
        text = extract_text(filename, data)
        remaining -= len(text)
        if remaining < 0:
            raise AppError(ErrorCode.VALIDATION_ERROR, "附件文本合计超过 12,000 字符", status_code=422)
        blocks.append(f"[Attachment: {filename}]\n{text}\n[/Attachment]")
        prepared_attachments.append(
            PreparedAttachment(
                filename=filename,
                data=data,
                text=text,
                chars=len(text),
                content_type=mimetypes.guess_type(filename)[0] or "application/octet-stream",
            )
        )
    if payload.content:
        blocks.append(payload.content)
    content = "\n\n".join(blocks)
    if len(content) > MESSAGE_MAX_CHARS:
        raise AppError(ErrorCode.VALIDATION_ERROR, "消息与附件合计超过 30,000 字符", status_code=422)
    return PreparedMessage(content, tuple(image_urls), tuple(prepared_attachments))


def _register_upload_artifact(
    db: Session,
    *,
    attachment_id: str,
    run_id: str | None,
    agent_id: str | None,
    conversation_id: str,
    item: PreparedAttachment,
) -> None:
    """把上传附件登记成产物，供 docx_id / pptx_id 等只读挂载使用。"""
    if run_id is None:
        return
    artifact = ToolArtifact(
        invocation_id=f"upload-{attachment_id}",
        run_id=run_id,
        agent_id=agent_id,
        conversation_id=conversation_id,
        # 用 tool_name 区分来源：executor 产物是工具名，上传件固定为 upload。
        tool_name="upload",
        path=item.filename,
        size_bytes=len(item.data),
        sha256=hashlib.sha256(item.data).hexdigest(),
        sensitivity=sensitivity.effective(sensitivity.run_level()),
    )
    db.add(artifact)
    db.flush()
    key = artifact_storage_key(artifact)
    if key is None:
        return
    get_storage_backend().write_bytes(key, item.data)


def persist_message_attachments(
    db: Session,
    *,
    conversation_id: str,
    message_id: str,
    attachments: tuple[PreparedAttachment, ...],
    run_id: str | None = None,
    agent_id: str | None = None,
) -> list[MessageAttachment]:
    """把附件解析结果与原始字节挂到刚创建的用户消息上。

    文本仍留在 ``text`` 供审查/重放；原始字节由 ``attachment_originals`` 写入
    存储后端。存储写入失败不阻断消息落库，错误进日志，用户仍能继续对话。
    """
    rows: list[MessageAttachment] = []
    for item in attachments:
        row = MessageAttachment(
            conversation_id=conversation_id,
            message_id=message_id,
            filename=item.filename,
            bytes=len(item.data),
            text=item.text,
            chars=item.chars,
            content_type=item.content_type,
        )
        db.add(row)
        db.flush()
        try:
            attachment_originals.store(
                row,
                item.data,
                item.filename,
                content_type=item.content_type,
            )
        except Exception as exc:  # noqa: BLE001 - 原件是增强能力，存储暂不可用时不丢消息
            logger.warning(
                "Chat attachment original storage failed",
                extra={
                    "fields": {
                        "attachment_id": row.id,
                        "conversation_id": conversation_id,
                        "error_type": type(exc).__name__,
                    }
                },
                exc_info=True,
            )
        try:
            _register_upload_artifact(
                db,
                attachment_id=row.id,
                run_id=run_id,
                agent_id=agent_id,
                conversation_id=conversation_id,
                item=item,
            )
        except Exception as exc:  # noqa: BLE001 - 产物登记失败不阻断附件/消息
            logger.warning(
                "Chat attachment artifact registration failed",
                extra={
                    "fields": {
                        "attachment_id": row.id,
                        "conversation_id": conversation_id,
                        "error_type": type(exc).__name__,
                    }
                },
                exc_info=True,
            )
        rows.append(row)
    db.flush()
    return rows

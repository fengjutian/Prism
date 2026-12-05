"""Extract text from attachments before starting a chat run."""

import asyncio
import base64
import binascii
import json
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.models.entities import Run, ToolArtifact
from app.schemas.dto import CHAT_ATTACHMENT_MAX_BYTES, MESSAGE_MAX_CHARS, MessageCreate
from app.services.artifacts.service import can_read_artifact
from app.services.governance import guardrails, sensitivity
from app.services.knowledge_base.parsing import extract_text
from app.services.storage.binary_guard import assert_text_readable

_MAX_ATTACHMENT_CHARS = 12000
_IMAGE_TYPES = {
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "webp": "image/webp",
}


@dataclass(frozen=True)
class PreparedMessage:
    content: str
    image_urls: tuple[str, ...] = ()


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
            prepared = PreparedMessage(guard.text, prepared.image_urls)
    if not references:
        return prepared
    content = (
        f"{prepared.content}\n\nSelected conversation artifacts (use artifact_id in "
        f"the matching executor tool input when needed):\n{json.dumps(references, ensure_ascii=False)}"
    ).lstrip()
    if len(content) > MESSAGE_MAX_CHARS:
        raise AppError(ErrorCode.VALIDATION_ERROR, "消息与附件合计超过 30,000 字符", status_code=422)
    return PreparedMessage(content, prepared.image_urls)


def _extract_message_content(payload: MessageCreate) -> PreparedMessage:
    remaining = _MAX_ATTACHMENT_CHARS
    blocks: list[str] = []
    image_urls: list[str] = []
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
    if payload.content:
        blocks.append(payload.content)
    content = "\n\n".join(blocks)
    if len(content) > MESSAGE_MAX_CHARS:
        raise AppError(ErrorCode.VALIDATION_ERROR, "消息与附件合计超过 30,000 字符", status_code=422)
    return PreparedMessage(content, tuple(image_urls))

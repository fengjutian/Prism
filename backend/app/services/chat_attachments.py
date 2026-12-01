"""Extract text from attachments before starting a chat run."""

import asyncio
import base64
import binascii

from app.core.errors import AppError, ErrorCode
from app.schemas.dto import CHAT_ATTACHMENT_MAX_BYTES, MESSAGE_MAX_CHARS, MessageCreate
from app.services.knowledge_base.parsing import extract_text

_MAX_ATTACHMENT_CHARS = 12000


async def prepare_message_content(payload: MessageCreate) -> str:
    if not payload.attachments:
        return payload.content
    return await asyncio.to_thread(_extract_message_content, payload)


def _extract_message_content(payload: MessageCreate) -> str:
    remaining = _MAX_ATTACHMENT_CHARS
    blocks: list[str] = []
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

        text = extract_text(filename, data)
        remaining -= len(text)
        if remaining < 0:
            raise AppError(
                ErrorCode.VALIDATION_ERROR, "附件文本合计超过 12,000 字符", status_code=422
            )
        blocks.append(f"[Attachment: {filename}]\n{text}\n[/Attachment]")
    if payload.content:
        blocks.append(payload.content)
    content = "\n\n".join(blocks)
    if len(content) > MESSAGE_MAX_CHARS:
        raise AppError(
            ErrorCode.VALIDATION_ERROR, "消息与附件合计超过 30,000 字符", status_code=422
        )
    return content

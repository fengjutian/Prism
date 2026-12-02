"""Extract text from attachments before starting a chat run."""

import asyncio
import base64
import binascii
from dataclasses import dataclass

from app.core.errors import AppError, ErrorCode
from app.schemas.dto import CHAT_ATTACHMENT_MAX_BYTES, MESSAGE_MAX_CHARS, MessageCreate
from app.services.binary_guard import assert_text_readable
from app.services.knowledge_base.parsing import extract_text

_MAX_ATTACHMENT_CHARS = 12000
_IMAGE_TYPES = {
    "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "webp": "image/webp",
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


async def prepare_message_content(payload: MessageCreate) -> PreparedMessage:
    if not payload.attachments:
        return PreparedMessage(payload.content)
    return await asyncio.to_thread(_extract_message_content, payload)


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
    return PreparedMessage(content, tuple(image_urls))

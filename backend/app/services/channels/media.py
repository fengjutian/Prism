"""入站图片下载：平台媒体句柄 → data URL。

只在 `CHANNEL_MEDIA_ENABLED=true` 时启用；下载失败、超限、非图片一律跳过，
由上层按 `unsupported_parts` 回可解释提示，不让一条坏图阻断整条消息。
"""

from __future__ import annotations

import base64
import logging

from prism_gateway import BaseChannel, InboundMessage

from app.core.config import settings

logger = logging.getLogger(__name__)

MAX_IMAGES = 4
_ALLOWED = {"image/png", "image/jpeg", "image/webp"}


async def download_images(channel: BaseChannel, message: InboundMessage) -> tuple[str, ...]:
    if not settings.channel_media_enabled:
        return ()
    urls: list[str] = []
    for part in message.parts:
        if part.kind != "image" or len(urls) >= MAX_IMAGES:
            continue
        try:
            media = await channel.download_media(part)
        except Exception as exc:  # noqa: BLE001 - 单张图失败不影响文字/其它图
            logger.warning(
                "channel media download failed",
                extra={
                    "fields": {
                        "channel_id": message.channel.channel_id,
                        "error_type": type(exc).__name__,
                    }
                },
            )
            continue
        if media is None or not media.data:
            continue
        if len(media.data) > settings.channel_media_max_bytes:
            logger.warning(
                "channel media too large",
                extra={"fields": {"channel_id": message.channel.channel_id, "bytes": len(media.data)}},
            )
            continue
        media_type = media.media_type if media.media_type in _ALLOWED else ""
        if not media_type:
            continue
        urls.append(f"data:{media_type};base64,{base64.b64encode(media.data).decode('ascii')}")
    return tuple(urls)

"""L2 入站图片下载：网关进程下载后以 base64 交给宿主。

为什么由网关下载：渠道凭据只在网关进程里解密，后端不持有平台 token。
图片有上限与数量上限，失败只跳过该图，不影响文字消息。
"""

from __future__ import annotations

import base64

from prism_gateway import BaseChannel, InboundMessage

_MAX_IMAGES = 4
_ALLOWED = {"image/png", "image/jpeg", "image/webp"}


async def download_images(
    channel: BaseChannel,
    message: InboundMessage,
    *,
    max_bytes: int,
) -> list[dict[str, str]]:
    images: list[dict[str, str]] = []
    total_bytes = 0
    for part in message.parts:
        if part.kind != "image" or len(images) >= _MAX_IMAGES:
            continue
        try:
            media = await channel.download_media(part)
        except Exception:  # noqa: BLE001 - 单张图失败不阻断整条消息
            continue
        if media is None or not media.data:
            continue
        if total_bytes + len(media.data) > max_bytes:
            continue
        if media.media_type not in _ALLOWED:
            continue
        total_bytes += len(media.data)
        images.append(
            {
                "media_type": media.media_type,
                "filename": media.filename[:200],
                "data_base64": base64.b64encode(media.data).decode("ascii"),
            }
        )
    return images

"""媒体落盘。

接口先立住：v1 只支持文本，但 `ContentPart` 已经能表达图片/文件，
宿主接入媒体时不需要改契约。

落盘策略刻意不信任平台给的文件名：

- 路径用 `channel_id/yyyy-mm/<ulid>`，**不含任何用户输入**；
- 扩展名由 `media_type` 白名单映射，映射不到就不给扩展名；
- 写之前校验最终路径仍在根目录内（防 `..` 与符号链接逃逸）。

这样「重名覆盖」「`../` 穿越」「文件名里的控制字符」三个问题一次解决。
"""

from __future__ import annotations

import os
import secrets
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from prism_gateway.errors import BadRequest
from prism_gateway.models import ContentPart

# 只允许这些扩展名；平台给的 filename 一律忽略。
MEDIA_TYPE_EXTENSIONS = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/gif": ".gif",
    "image/webp": ".webp",
    "audio/mpeg": ".mp3",
    "audio/amr": ".amr",
    "audio/wav": ".wav",
    "video/mp4": ".mp4",
    "application/pdf": ".pdf",
}


class StoredMedia:
    """一个已落盘的附件。`path` 是相对根目录的路径，落库也只存它。"""

    __slots__ = ("key", "size", "media_type")

    def __init__(self, key: str, size: int, media_type: str) -> None:
        self.key = key
        self.size = size
        self.media_type = media_type

    def __repr__(self) -> str:  # 不打印绝对路径
        return f"StoredMedia(key={self.key!r}, size={self.size}, media_type={self.media_type!r})"


class MediaBackend(Protocol):
    async def save(self, part: ContentPart, *, channel_id: str) -> StoredMedia: ...
    def open(self, stored: StoredMedia) -> AsyncIterator[bytes]: ...
    async def delete(self, stored: StoredMedia) -> None: ...


def _ulid_like() -> str:
    """时间有序 + 随机后缀，避免同一秒内碰撞。"""
    stamp = int(time.time() * 1000)
    return f"{stamp:013d}{secrets.token_hex(8)}"


class FileSystemMediaBackend:
    """默认实现：`root/<channel_id>/<yyyy-mm>/<ulid><ext>`。"""

    def __init__(self, root: str | Path, *, max_bytes: int = 10 * 1024 * 1024) -> None:
        self.root = Path(root).expanduser().resolve()
        self.max_bytes = max_bytes

    def _safe_path(self, key: str) -> Path:
        candidate = (self.root / key).resolve()
        if candidate != self.root and self.root not in candidate.parents:
            raise BadRequest("附件路径越界")
        return candidate

    async def save(self, part: ContentPart, *, channel_id: str) -> StoredMedia:
        if part.size > self.max_bytes > 0:
            raise BadRequest(f"附件超过上限 {self.max_bytes} 字节")
        extension = MEDIA_TYPE_EXTENSIONS.get(part.media_type, "")
        month = datetime.now(UTC).strftime("%Y-%m")
        safe_channel = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in channel_id) or "unknown"
        key = f"{safe_channel}/{month}/{_ulid_like()}{extension}"
        target = self._safe_path(key)
        target.parent.mkdir(parents=True, exist_ok=True)

        tmp = target.with_suffix(target.suffix + ".part")
        written = 0
        with tmp.open("wb") as handle:
            async for chunk in _iter_part(part):
                written += len(chunk)
                if self.max_bytes and written > self.max_bytes:
                    handle.close()
                    tmp.unlink(missing_ok=True)
                    raise BadRequest(f"附件超过上限 {self.max_bytes} 字节")
                handle.write(chunk)
        os.replace(tmp, target)
        return StoredMedia(key=key, size=written, media_type=part.media_type)

    def open(self, stored: StoredMedia) -> AsyncIterator[bytes]:
        return _iter_file(self._safe_path(stored.key))

    async def delete(self, stored: StoredMedia) -> None:
        self._safe_path(stored.key).unlink(missing_ok=True)


async def _iter_part(part: ContentPart) -> AsyncIterator[bytes]:
    """`ContentPart` 只带 url / text；真正的字节由宿主下载后写进来（P1）。"""
    if part.text:
        yield part.text.encode("utf-8")
    elif part.url and part.url.startswith("file:///"):
        async for chunk in _iter_file(Path(part.url[8:])):
            yield chunk
    else:
        raise BadRequest("ContentPart 没有可落盘的内容")


async def _iter_file(path: Path, chunk_size: int = 64 * 1024) -> AsyncIterator[bytes]:
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            yield chunk

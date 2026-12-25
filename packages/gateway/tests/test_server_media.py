"""L2 网关媒体下载：数量、上限与类型过滤。"""

from __future__ import annotations

import asyncio

from prism_gateway import ChannelRef, ContentPart, DownloadedMedia, InboundMessage, Subject
from prism_gateway.server.media import download_images


class FakeChannel:
    def __init__(self, data: bytes, media_type: str = "image/png") -> None:
        self.data = data
        self.media_type = media_type
        self.calls = 0

    async def download_media(self, part: ContentPart):
        self.calls += 1
        return DownloadedMedia(data=self.data, filename="a.png", media_type=self.media_type)


def _message(count: int = 1) -> InboundMessage:
    return InboundMessage(
        channel=ChannelRef(channel_id="c1", kind="feishu"),
        event_id="e1",
        subject=Subject(external_id="u1"),
        text="",
        parts=tuple(ContentPart(kind="image", ref=f"img_{index}") for index in range(count)),
        unsupported_parts=("image",),
    )


def test_downloads_image_as_base64():
    channel = FakeChannel(b"\x89PNG")
    images = asyncio.run(download_images(channel, _message(), max_bytes=1024))
    assert images == [
        {"media_type": "image/png", "filename": "a.png", "data_base64": "iVBORw=="}
    ]


def test_skips_oversize_and_unknown_type():
    assert asyncio.run(download_images(FakeChannel(b"12345"), _message(), max_bytes=2)) == []
    assert (
        asyncio.run(
            download_images(FakeChannel(b"x", media_type="application/pdf"), _message(), max_bytes=1024)
        )
        == []
    )


def test_caps_at_four_images():
    channel = FakeChannel(b"x")
    images = asyncio.run(download_images(channel, _message(6), max_bytes=1024))
    assert len(images) == 4
    assert channel.calls == 4

"""入站图片下载：开关、上限与 data URL。"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from prism_gateway import ChannelRef, ContentPart, DownloadedMedia, InboundMessage, Subject

from app.core.config import settings
from app.db.session import SessionLocal
from app.services.channels import core
from app.services.channels.media import download_images


class FakeChannel:
    def __init__(self, data: bytes = b"\x89PNG\r\n\x1a\nx", media_type: str = "image/png") -> None:
        self.data = data
        self.media_type = media_type
        self.calls = 0

    async def download_media(self, part: ContentPart):
        self.calls += 1
        return DownloadedMedia(data=self.data, filename="a.png", media_type=self.media_type)


def _message() -> InboundMessage:
    return InboundMessage(
        channel=ChannelRef(channel_id="c1", kind="feishu"),
        event_id="e1",
        subject=Subject(external_id="u1"),
        text="",
        parts=(ContentPart(kind="image", ref="img_1"),),
        unsupported_parts=("image",),
    )


def test_download_images_builds_data_url(monkeypatch):
    monkeypatch.setattr(settings, "channel_media_enabled", True, raising=False)
    monkeypatch.setattr(settings, "channel_media_max_bytes", 1024, raising=False)
    channel = FakeChannel()
    urls = asyncio.run(download_images(channel, _message()))
    assert len(urls) == 1
    assert urls[0].startswith("data:image/png;base64,")
    assert channel.calls == 1


def test_download_images_disabled_does_not_call(monkeypatch):
    monkeypatch.setattr(settings, "channel_media_enabled", False, raising=False)
    channel = FakeChannel()
    assert asyncio.run(download_images(channel, _message())) == ()
    assert channel.calls == 0


def test_download_images_skips_oversize(monkeypatch):
    monkeypatch.setattr(settings, "channel_media_enabled", True, raising=False)
    monkeypatch.setattr(settings, "channel_media_max_bytes", 2, raising=False)
    assert asyncio.run(download_images(FakeChannel(), _message())) == ()


def test_download_images_skips_unknown_type(monkeypatch):
    monkeypatch.setattr(settings, "channel_media_enabled", True, raising=False)
    monkeypatch.setattr(settings, "channel_media_max_bytes", 1024, raising=False)
    assert asyncio.run(download_images(FakeChannel(media_type="application/pdf"), _message())) == ()


def test_handle_inbound_passes_image_urls_to_agent(monkeypatch, agent, conversation):
    class FakeRuntime:
        def __init__(self):
            self.seen: tuple[str, ...] = ()

        async def respond(self, db, conversation, text, *, image_urls=(), **kwargs):  # noqa: ARG002
            self.seen = image_urls
            return SimpleNamespace(id="u"), SimpleNamespace(content="ok")

    runtime = FakeRuntime()
    monkeypatch.setattr(core, "conversation_dispatcher", runtime)
    with SessionLocal() as db:
        result = asyncio.run(
            core.handle_inbound(
                db,
                agent_id=agent["id"],
                text="",
                external_user_id="u1",
                conversation_id=conversation["id"],
                image_urls=("data:image/png;base64,AAAA",),
            )
        )
    assert result[2] == "ok"
    assert runtime.seen == ("data:image/png;base64,AAAA",)

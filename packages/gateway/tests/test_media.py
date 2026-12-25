"""媒体落盘：路径、大小与扩展名三条边界。"""

from __future__ import annotations

import asyncio

import pytest

from prism_gateway import BadRequest, ContentPart, FileSystemMediaBackend, StoredMedia


def _backend(tmp_path, **kwargs) -> FileSystemMediaBackend:
    return FileSystemMediaBackend(tmp_path / "media", **kwargs)


def test_media_rejects_path_escape(tmp_path):
    backend = _backend(tmp_path)
    with pytest.raises(BadRequest):
        backend.open(StoredMedia("../escape.png", 1, "image/png"))


def test_media_rejects_absolute_key(tmp_path):
    backend = _backend(tmp_path)
    with pytest.raises(BadRequest):
        backend.open(StoredMedia("/etc/passwd", 1, "text/plain"))


def test_media_round_trips_and_maps_extension(tmp_path):
    backend = _backend(tmp_path)

    async def scenario():
        stored = await backend.save(
            ContentPart(kind="image", text="abc", media_type="image/png"),
            channel_id="../c/1",
        )
        assert stored.size == 3
        assert stored.key.startswith("___c_1/")
        assert stored.key.endswith(".png")
        assert ".." not in stored.key
        data = b"".join([chunk async for chunk in backend.open(stored)])
        assert data == b"abc"
        await backend.delete(stored)
        assert not (backend.root / stored.key).exists()

    asyncio.run(scenario())


def test_media_unknown_type_has_no_extension(tmp_path):
    backend = _backend(tmp_path)

    async def scenario():
        stored = await backend.save(
            ContentPart(kind="file", text="x", media_type="application/zip"),
            channel_id="c1",
        )
        assert "." not in stored.key.rsplit("/", 1)[-1]
        await backend.delete(stored)

    asyncio.run(scenario())


def test_media_rejects_declared_oversize(tmp_path):
    backend = _backend(tmp_path, max_bytes=4)

    async def scenario():
        with pytest.raises(BadRequest):
            await backend.save(
                ContentPart(kind="file", text="x", media_type="text/plain", size=5),
                channel_id="c1",
            )

    asyncio.run(scenario())


def test_media_stops_writing_when_stream_exceeds_limit(tmp_path):
    backend = _backend(tmp_path, max_bytes=4)

    async def scenario():
        with pytest.raises(BadRequest):
            await backend.save(
                ContentPart(kind="file", text="12345", media_type="text/plain"),
                channel_id="c1",
            )
        assert not list(backend.root.rglob("*.part"))

    asyncio.run(scenario())

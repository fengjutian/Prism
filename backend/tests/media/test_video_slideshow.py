"""Slideshow video: ffmpeg gate and image sequence output."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.core.errors import AppError
from app.services.media import video

pytestmark = pytest.mark.skipif(not video.ffmpeg_available(), reason="需要 ffmpeg 才能跑真实视频合成")


def _png(path: Path, color: tuple[int, int, int]) -> None:
    from PIL import Image

    Image.new("RGB", (64, 36), color).save(path)


def test_build_slideshow_writes_mp4(tmp_path: Path):
    first = tmp_path / "first.png"
    second = tmp_path / "second.png"
    _png(first, (20, 80, 160))
    _png(second, (200, 120, 40))
    output = tmp_path / "slideshow.mp4"

    video.build_slideshow([first, second], output, seconds_per_image=1)

    assert output.is_file()
    assert output.stat().st_size > 0
    assert output.read_bytes()[4:8] == b"ftyp"


def test_missing_ffmpeg_returns_explicit_error(tmp_path: Path, monkeypatch):
    target = tmp_path / "out.mp4"
    monkeypatch.setattr(video.shutil, "which", lambda _name: None)

    with pytest.raises(AppError) as excinfo:
        video.build_slideshow([tmp_path / "x.png"], target, seconds_per_image=1)
    assert "ffmpeg" in str(excinfo.value.message)
    assert excinfo.value.status_code == 422

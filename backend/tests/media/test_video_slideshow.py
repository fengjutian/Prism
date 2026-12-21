"""Slideshow video: ffmpeg gate and image sequence output."""

from __future__ import annotations

import hashlib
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


@pytest.mark.skipif(not video.pptx_rendering_available(), reason="需要 LibreOffice + PyMuPDF")
def test_pptx_pages_are_rendered_to_png(tmp_path: Path):
    pytest.importorskip("pptx")
    from pptx import Presentation

    deck = Presentation()
    for index in range(2):
        slide = deck.slides.add_slide(deck.slide_layouts[1])
        slide.shapes.title.text = f"第 {index + 1} 页"
        slide.placeholders[1].text_frame.text = "正文"
    source = tmp_path / "deck.pptx"
    deck.save(str(source))

    pages = video.render_pptx_pages(source, tmp_path / "rendered")

    assert len(pages) == 2
    assert all(page.is_file() and page.stat().st_size > 0 for page in pages)


@pytest.mark.skipif(
    not (video.ffmpeg_available() and video.pptx_rendering_available()),
    reason="需要 ffmpeg + LibreOffice + PyMuPDF",
)
def test_video_slideshow_tool_accepts_pptx_artifact(tmp_path: Path):
    import asyncio

    pytest.importorskip("pptx")
    from pptx import Presentation

    from app.db.session import SessionLocal
    from app.services.artifacts.service import ArtifactStore, CollectedArtifact
    from app.services.tooling.builtin.video import run_video_slideshow

    deck = Presentation()
    for index in range(2):
        slide = deck.slides.add_slide(deck.slide_layouts[1])
        slide.shapes.title.text = f"第 {index + 1} 页"
    source = tmp_path / "deck.pptx"
    deck.save(str(source))
    digest = hashlib.sha256(source.read_bytes()).hexdigest()

    with SessionLocal() as db:
        row = ArtifactStore(db).persist(
            invocation_id="inv-pptx-source",
            run_id="run-pptx-source",
            tool_name="upload",
            artifacts=[
                CollectedArtifact(
                    relative_path="deck.pptx",
                    source=source,
                    size=source.stat().st_size,
                    sha256=digest,
                )
            ],
        )[0]
        row_id = row.id
        db.commit()
        result = asyncio.run(
            run_video_slideshow(
                db,
                {"pptx_id": row_id, "seconds_per_image": 1},
                run_id="run-pptx-slideshow",
                invocation_id="inv-pptx-slideshow",
            )
        )
        db.commit()
    assert result["artifact_id"] != row_id
    assert result["duration_seconds"] == 2
    assert result["cover_artifact_id"]

"""Backend slideshow rendering: image sequence -> MP4 via ffmpeg."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

from app.core.errors import AppError, ErrorCode

MAX_IMAGES = 60


def ffmpeg_available() -> bool:
    return shutil.which("ffmpeg") is not None


def build_slideshow(image_paths: list[Path], output: Path, *, seconds_per_image: float) -> None:
    if not ffmpeg_available():
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "服务端未安装 ffmpeg，无法生成幻灯片视频",
            status_code=422,
        )
    if not image_paths:
        raise AppError(ErrorCode.VALIDATION_ERROR, "至少需要一张图片", status_code=422)
    if len(image_paths) > MAX_IMAGES:
        raise AppError(ErrorCode.VALIDATION_ERROR, f"最多支持 {MAX_IMAGES} 张图片", status_code=422)
    if not 0.5 <= seconds_per_image <= 30:
        raise AppError(ErrorCode.VALIDATION_ERROR, "seconds_per_image 需在 0.5 到 30 之间", status_code=422)

    with tempfile.TemporaryDirectory() as temp_dir:
        root = Path(temp_dir)
        lines: list[str] = []
        copied: list[Path] = []
        for index, source in enumerate(image_paths):
            suffix = source.suffix.lower() or ".png"
            target = root / f"frame-{index:04d}{suffix}"
            shutil.copyfile(source, target)
            copied.append(target)
        for target in copied:
            lines.append(f"file '{target.as_posix()}'")
            lines.append(f"duration {seconds_per_image}")
        # concat demuxer 需要再列一次最后一张，否则末帧时长会被截掉。
        lines.append(f"file '{copied[-1].as_posix()}'")
        list_file = root / "frames.txt"
        list_file.write_text("\n".join(lines), encoding="utf-8")
        command = [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(list_file),
            "-vf",
            "fps=30,scale=1280:720:force_original_aspect_ratio=decrease,"
            "pad=1280:720:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p",
            "-c:v",
            "libx264",
            "-movflags",
            "+faststart",
            str(output),
        ]
        result = subprocess.run(command, capture_output=True, check=False)
    if result.returncode != 0:
        raise AppError(
            ErrorCode.INTERNAL_ERROR,
            "幻灯片视频生成失败（ffmpeg 返回错误）",
            status_code=500,
        )

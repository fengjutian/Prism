"""Backend slideshow rendering: image sequence -> MP4 via ffmpeg."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from functools import partial
from importlib import import_module
from pathlib import Path

from app.core.errors import AppError, ErrorCode

_load_pymupdf = partial(import_module, "pymupdf")


MAX_IMAGES = 60
MAX_PPTX_PAGES = 200


def ffmpeg_available() -> bool:
    return shutil.which("ffmpeg") is not None


def _soffice_path() -> str | None:
    for candidate in ("soffice", "libreoffice", "soffice.com"):
        found = shutil.which(candidate)
        if found:
            return found
    return None


def pptx_rendering_available() -> bool:
    if _soffice_path() is None:
        return False
    try:
        _load_pymupdf()
    except ImportError:
        return False
    return True


def render_pptx_pages(pptx_path: Path, output_dir: Path) -> list[Path]:
    """用 LibreOffice 把 pptx 转 PDF，再用 PyMuPDF 逐页渲染成 PNG。"""
    soffice = _soffice_path()
    if soffice is None:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "服务端未安装 LibreOffice（soffice），无法直接渲染 .pptx",
            status_code=422,
        )
    if not pptx_path.is_file():
        raise AppError(ErrorCode.NOT_FOUND, "pptx 产物文件不存在", status_code=404)
    try:
        pymupdf = _load_pymupdf()
    except ImportError:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "服务端未安装 PyMuPDF，无法把 PDF 页面渲染成图片",
            status_code=422,
        ) from None

    output_dir.mkdir(parents=True, exist_ok=True)
    profile_dir = output_dir / "lo-profile"
    profile_dir.mkdir(exist_ok=True)
    command = [
        soffice,
        "--headless",
        "--norestore",
        "--nolockcheck",
        "--nodefault",
        "--nofirststartwizard",
        f"-env:UserInstallation={profile_dir.resolve().as_uri()}",
        "--convert-to",
        "pdf",
        "--outdir",
        str(output_dir),
        str(pptx_path),
    ]
    try:
        result = subprocess.run(command, capture_output=True, check=False, timeout=180)
    except subprocess.TimeoutExpired:
        raise AppError(ErrorCode.VALIDATION_ERROR, "pptx 渲染超时", status_code=422) from None
    pdf_path = output_dir / f"{pptx_path.stem}.pdf"
    if result.returncode != 0 or not pdf_path.is_file():
        raise AppError(ErrorCode.VALIDATION_ERROR, "pptx 渲染 PDF 失败", status_code=422)

    pages: list[Path] = []
    with pymupdf.open(pdf_path) as document:
        if document.page_count == 0:
            raise AppError(ErrorCode.VALIDATION_ERROR, "pptx 中没有可渲染的页面", status_code=422)
        if document.page_count > MAX_PPTX_PAGES:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                f"pptx 页数超过上限（最多 {MAX_PPTX_PAGES} 页）",
                status_code=422,
            )
        for index, page in enumerate(document):
            target = output_dir / f"slide-{index + 1:04d}.png"
            page.get_pixmap(dpi=144).save(target)
            pages.append(target)
    return pages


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

"""Backend video tools: slideshow from image artifacts."""

from __future__ import annotations

import asyncio
import hashlib
import os
import tempfile
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.models.entities import ToolDefinition
from app.services.artifacts.service import ArtifactStore, CollectedArtifact
from app.services.media.video import MAX_IMAGES, build_slideshow, render_pptx_pages

VIDEO_SLIDESHOW_TOOL = "video.slideshow"

VIDEO_SLIDESHOW_SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {
        "image_ids": {
            "type": "array",
            "items": {"type": "string", "minLength": 1},
            "minItems": 1,
            "maxItems": MAX_IMAGES,
            "description": "按顺序排列的图片产物 id（来自 chart / media.generate_image 等）。",
        },
        "pptx_id": {
            "type": "string",
            "minLength": 1,
            "description": "可选：pptx 产物 id；由后端 LibreOffice 渲染成图片序列后合成视频。",
        },
        "seconds_per_image": {"type": "number", "minimum": 0.5, "maximum": 30, "default": 5},
    },
    "additionalProperties": False,
}


def ensure_video_tools(db: Session) -> list[str]:
    if db.scalar(select(ToolDefinition.id).where(ToolDefinition.name == VIDEO_SLIDESHOW_TOOL)):
        return []
    db.add(
        ToolDefinition(
            name=VIDEO_SLIDESHOW_TOOL,
            description=(
                "把多张图片产物或一份 pptx 产物合成无声 MP4 幻灯片视频并登记为产物；"
                "image_ids 与 pptx_id 二选一。后端需要 ffmpeg；pptx 还需要 LibreOffice，"
                "缺依赖时明确返回 422。返回 artifact_id 与封面图 artifact_id。"
            ),
            input_schema=VIDEO_SLIDESHOW_SCHEMA,
            execution_type="builtin",
            enabled=True,
            read_only=False,
            timeout_seconds=120.0,
        )
    )
    db.flush()
    return [VIDEO_SLIDESHOW_TOOL]


async def run_video_slideshow(
    db: Session,
    arguments: dict[str, object],
    *,
    run_id: str,
    invocation_id: str,
) -> dict[str, object]:
    raw_ids = arguments.get("image_ids")
    pptx_id = str(arguments.get("pptx_id") or "").strip()
    has_images = isinstance(raw_ids, list) and bool(raw_ids)
    if raw_ids is not None and not isinstance(raw_ids, list):
        raise AppError(ErrorCode.VALIDATION_ERROR, "image_ids 必须是数组", status_code=422)
    if has_images == bool(pptx_id):
        raise AppError(ErrorCode.VALIDATION_ERROR, "image_ids 与 pptx_id 必须且只能提供一个", status_code=422)
    image_ids = [str(item) for item in raw_ids] if has_images and isinstance(raw_ids, list) else []
    if len(image_ids) > MAX_IMAGES:
        raise AppError(ErrorCode.VALIDATION_ERROR, f"最多支持 {MAX_IMAGES} 张图片", status_code=422)
    seconds = arguments.get("seconds_per_image", 5)
    if isinstance(seconds, bool) or not isinstance(seconds, int | float):
        raise AppError(ErrorCode.VALIDATION_ERROR, "seconds_per_image 必须是数字", status_code=422)
    seconds = float(seconds)
    store = ArtifactStore(db)
    fd, raw_output = tempfile.mkstemp(suffix=".mp4")
    os.close(fd)
    output = Path(raw_output)
    rows: list = []
    cover_row = None
    try:
        with tempfile.TemporaryDirectory() as render_dir:
            if pptx_id:
                pptx_path = store.resolve_input(pptx_id)
                if pptx_path is None or not pptx_path.is_file():
                    raise AppError(ErrorCode.NOT_FOUND, f"pptx 产物不存在或不可读：{pptx_id}", status_code=404)
                if pptx_path.suffix.lower() != ".pptx":
                    raise AppError(ErrorCode.VALIDATION_ERROR, "pptx_id 指向的不是 .pptx 文件", status_code=422)
                paths = await asyncio.to_thread(render_pptx_pages, pptx_path, Path(render_dir))
                cover_source = paths[0]
                cover_suffix = cover_source.suffix.lower() or ".png"
            else:
                paths = []
                for artifact_id in image_ids:
                    path = store.resolve_input(artifact_id)
                    if path is None or not path.is_file():
                        raise AppError(
                            ErrorCode.NOT_FOUND,
                            f"图片产物不存在或不可读：{artifact_id}",
                            status_code=404,
                        )
                    paths.append(path)
                cover_source = None
                cover_suffix = ""
            await asyncio.to_thread(build_slideshow, paths, output, seconds_per_image=seconds)
            if not output.is_file() or output.stat().st_size == 0:
                raise AppError(ErrorCode.INTERNAL_ERROR, "幻灯片视频生成失败（没有产出文件）", status_code=500)
            digest = hashlib.sha256(output.read_bytes()).hexdigest()
            artifacts = [
                CollectedArtifact(
                    relative_path=f"slideshow-{digest[:12]}.mp4",
                    source=output,
                    size=output.stat().st_size,
                    sha256=digest,
                )
            ]
            cover_row = None
            if cover_source is not None:
                cover_bytes = cover_source.read_bytes()
                cover_digest = hashlib.sha256(cover_bytes).hexdigest()
                artifacts.append(
                    CollectedArtifact(
                        relative_path=f"slideshow-cover-{cover_digest[:12]}{cover_suffix}",
                        source=cover_source,
                        size=len(cover_bytes),
                        sha256=cover_digest,
                    )
                )
                rows = ArtifactStore(db).persist(
                    invocation_id=invocation_id,
                    run_id=run_id,
                    tool_name=VIDEO_SLIDESHOW_TOOL,
                    artifacts=artifacts,
                )
                if len(rows) > 1:
                    cover_row = rows[1]
            else:
                rows = ArtifactStore(db).persist(
                    invocation_id=invocation_id,
                    run_id=run_id,
                    tool_name=VIDEO_SLIDESHOW_TOOL,
                    artifacts=artifacts,
                )
    finally:
        output.unlink(missing_ok=True)
    if not rows:
        raise AppError(ErrorCode.INTERNAL_ERROR, "生成的视频未能登记为产物", status_code=500)
    row = rows[0]
    cover_artifact_id = cover_row.id if cover_row is not None else (image_ids[0] if image_ids else "")
    return {
        "artifact_id": row.id,
        "path": row.path,
        "sha256": row.sha256,
        "size": row.size_bytes,
        "duration_seconds": seconds * len(paths),
        "cover_artifact_id": cover_artifact_id,
    }

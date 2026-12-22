"""图片工作区中间件：把工具在工作区产出的图片回灌给模型。

**要解决的问题**：工具（隔离执行器）在工作区里画了图、导出了图表，
但产物只是「一个文件路径」——模型看不见它。参考实现（Octop）用
LangChain 中间件在**构造模型请求的那一刻**展开图片引用；本仓库没有
中间件层，所以等价的落点是「产物图片 → 下一轮模型请求」。

**字节的生命周期**：只在构造模型请求的那一刻存在。
不落库、不进会话历史、不进 `ToolInvocation.result`——
会话历史里只有图片的路径，base64 只在内存里活一次请求。

**取字节的路径**：只认**已登记的产物记录**（`ArtifactStore` /
`stored_path`），不自己拼路径读文件——那会绕开租户隔离。
"""

from __future__ import annotations

import base64
import io
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from functools import partial
from importlib import import_module

from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.entities import ToolArtifact
from app.services.artifacts.service import can_read_artifact, stored_path
from app.services.storage.binary_guard import image_media_type, is_image

_load_image = partial(import_module, "PIL.Image")


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class WorkspaceImage:
    """一张准备回灌给模型的图片。

    `data` 是**已经压进上限**的字节；`path` 是产物在工作区里的相对路径
    （给模型看的说明文字，不含宿主机路径）。
    """

    path: str
    data: bytes
    media_type: str
    width: int | None = None
    height: int | None = None


def _dimensions(data: bytes) -> tuple[int | None, int | None]:
    """图片尺寸；取不到就留空（Pillow 不可用时降级）。"""
    try:
        Image = _load_image()
    except ImportError:
        return None, None
    try:
        with Image.open(io.BytesIO(data)) as image:
            width, height = image.size
        return int(width), int(height)
    except Exception:  # noqa: BLE001 - 取不到尺寸不影响回灌
        return None, None


def _encode(image, fmt: str, max_bytes: int) -> bytes | None:
    """把图片编码成不超过上限的字节；实在压不进去返回 None。"""
    target = "JPEG" if fmt.upper() in {"JPEG", "JPG"} else "PNG"
    buffer = io.BytesIO()
    image.save(buffer, format=target, optimize=True)
    encoded = buffer.getvalue()
    if len(encoded) <= max_bytes:
        return encoded

    if target == "JPEG":
        for quality in (75, 60, 45, 30):
            buffer = io.BytesIO()
            image.save(buffer, format="JPEG", quality=quality, optimize=True)
            encoded = buffer.getvalue()
            if len(encoded) <= max_bytes:
                return encoded

    # 还是超：继续缩小尺寸（PNG 对质量不敏感，只能靠降分辨率）。
    current = image
    for _ in range(6):
        width, height = current.size
        if width <= 16 or height <= 16:
            break
        current = current.resize((max(1, width // 2), max(1, height // 2)))
        buffer = io.BytesIO()
        current.save(buffer, format=target, optimize=True)
        encoded = buffer.getvalue()
        if len(encoded) <= max_bytes:
            return encoded
    return None


def _shrink(data: bytes, *, max_bytes: int, max_edge: int) -> bytes | None:
    """缩放一张超限的图片；压不进上限返回 None。

    Pillow 不可用时**不缩放**（降级）：只按字节上限判断，
    超限的图片这一轮就不回灌。
    """
    try:
        Image = _load_image()
    except ImportError:  # pragma: no cover - 依赖缺失时的降级路径
        logger.warning("Pillow 未安装，工作区图片无法缩放")
        return None
    try:
        with Image.open(io.BytesIO(data)) as opened:
            opened.load()
            fmt = opened.format or "PNG"
            image = opened if opened.mode in {"RGB", "L"} else opened.convert("RGB")
            if max_edge > 0 and max(image.size) > max_edge:
                image = image.copy()
                image.thumbnail((max_edge, max_edge))
            return _encode(image, fmt, max_bytes)
    except Exception:  # noqa: BLE001 - 图片坏了就不回灌，不影响主流程
        logger.warning("工作区图片缩放失败", exc_info=True)
        return None


def fit_image(data: bytes, *, max_bytes: int, max_edge: int) -> bytes | None:
    """把图片压进上限。

    没超限就原样返回；超了先缩放，缩放后仍超就返回 None（这张不放）。
    """
    if max_bytes <= 0:
        return None
    if len(data) <= max_bytes:
        return data
    return _shrink(data, max_bytes=max_bytes, max_edge=max_edge)


def to_image_url(image: WorkspaceImage) -> str:
    """生成 data URL（构造模型请求时用）。"""
    encoded = base64.b64encode(image.data).decode("ascii")
    return f"data:{image.media_type};base64,{encoded}"


def collect_workspace_images(
    db: Session,
    artifact_ids: Sequence[str],
    *,
    max_count: int | None = None,
    max_bytes: int | None = None,
    max_edge: int | None = None,
) -> list[WorkspaceImage]:
    """从已登记的产物里挑出图片。

    - 字节只从**当前租户登记过的产物**里取（`ToolArtifact` 走 ORM 租户过滤，
      `stored_path` 再做一次目录包含性校验）；
    - 是不是图片**只看魔数**，不信扩展名；
    - 数量与字节上限来自 `settings.workspace_image_*`，可用参数覆盖（测试用）。
    """
    if not settings.workspace_image_enabled:
        return []
    count_limit = settings.workspace_image_max_count if max_count is None else max_count
    byte_limit = settings.workspace_image_max_bytes if max_bytes is None else max_bytes
    edge_limit = settings.workspace_image_max_edge if max_edge is None else max_edge
    if count_limit <= 0:
        return []

    images: list[WorkspaceImage] = []
    for artifact_id in artifact_ids:
        if len(images) >= count_limit:
            break
        artifact = db.get(ToolArtifact, artifact_id)
        if artifact is None or not can_read_artifact(db, artifact):
            continue
        host_path = stored_path(artifact)
        if host_path is None:
            continue
        try:
            data = host_path.read_bytes()
        except OSError:
            logger.warning("工作区图片读取失败", extra={"fields": {"path": artifact.path}})
            continue
        if not is_image(data):
            continue
        fitted = fit_image(data, max_bytes=byte_limit, max_edge=edge_limit)
        if fitted is None:
            logger.info(
                "工作区图片超过上限，本轮不回灌",
                extra={"fields": {"path": artifact.path, "bytes": len(data)}},
            )
            continue
        width, height = _dimensions(fitted)
        images.append(
            WorkspaceImage(
                path=artifact.path,
                data=fitted,
                media_type=image_media_type(fitted) or "image/png",
                width=width,
                height=height,
            )
        )
    return images

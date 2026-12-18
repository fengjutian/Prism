"""可下载的 ONNX 嵌入模型目录与下载器。

模型文件仍然不入仓库；这里只放**经过挑选的目录项**（当前是一个 MIT 许可的
中文 BGE 小模型），避免给「任意 URL 下载」开 SSRF 面。下载严格校验大小与
SHA-256（有值时），先写临时目录，全部成功后再整体换入模型目录。
"""

from __future__ import annotations

import hashlib
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

import httpx

from app.core.errors import AppError, ErrorCode
from app.services.knowledge_base import onnx_catalog
from app.services.model_providers.ollama_manager import PullProgress

Ont = Callable[[PullProgress], None]


@dataclass(frozen=True)
class OnnxDownloadFile:
    filename: str
    url: str
    size_bytes: int
    sha256: str = ""


@dataclass(frozen=True)
class OnnxDownloadModel:
    name: str
    display_name: str
    description: str
    license: str
    files: tuple[OnnxDownloadFile, ...]

    @property
    def size_bytes(self) -> int:
        return sum(item.size_bytes for item in self.files)


_DOWNLOADABLE: dict[str, OnnxDownloadModel] = {
    "bge-small-zh-v1.5": OnnxDownloadModel(
        name="bge-small-zh-v1.5",
        display_name="BGE Small ZH v1.5",
        description="中文语义向量模型，约 91 MB；MIT 许可（BAAI/bge-small-zh-v1.5 的 ONNX 转换）",
        license="MIT",
        files=(
            OnnxDownloadFile(
                filename=onnx_catalog.ONNX_FILENAME,
                url="https://huggingface.co/Xenova/bge-small-zh-v1.5/resolve/main/onnx/model.onnx",
                size_bytes=94851877,
                sha256="69a0b846f4f116b5e6aabf9546ea6754d02264f3211a13a1bd69b31b8040749a",
            ),
            OnnxDownloadFile(
                filename=onnx_catalog.TOKENIZER_FILENAME,
                url="https://huggingface.co/Xenova/bge-small-zh-v1.5/resolve/main/tokenizer.json",
                size_bytes=439125,
            ),
        ),
    ),
}


def catalog() -> list[OnnxDownloadModel]:
    return sorted(_DOWNLOADABLE.values(), key=lambda item: item.name)


def get_model(name: str) -> OnnxDownloadModel:
    candidate = onnx_catalog.validate_model_name(name)
    model = _DOWNLOADABLE.get(candidate) or _DOWNLOADABLE.get(candidate.removesuffix("-onnx"))
    if model is None:
        raise AppError(ErrorCode.VALIDATION_ERROR, f"不可下载的 ONNX 模型：{candidate}", status_code=422)
    return model


def _download_timeout() -> httpx.Timeout:
    # 单次读超时 60s；大文件分块流式写盘，不整包进内存。
    return httpx.Timeout(connect=10.0, read=60.0, write=60.0, pool=10.0)


async def download_model(name: str, on_progress: Ont) -> None:
    model = get_model(name)
    root = onnx_catalog.catalog_root()
    root.mkdir(parents=True, exist_ok=True)
    target = root / model.name
    installed = next(
        (item for item in onnx_catalog.scan_models() if item.name == model.name and item.usable),
        None,
    )
    if installed is not None:
        on_progress(
            PullProgress(
                status="already-installed",
                percent=100,
                completed=model.size_bytes,
                total=model.size_bytes,
            )
        )
        return
    if onnx_catalog.active_model_name() == model.name:
        raise AppError(
            ErrorCode.CONFLICT,
            f"不能覆盖正在使用的 ONNX 模型：{model.name}",
            status_code=409,
        )

    staging = root / f".{model.name}.{uuid4().hex}.tmp"
    staging.mkdir(parents=True)
    total = max(1, model.size_bytes)
    completed = 0
    try:
        async with httpx.AsyncClient(timeout=_download_timeout(), follow_redirects=True) as client:
            for item in model.files:
                destination = staging / item.filename
                hasher = hashlib.sha256()
                async with client.stream("GET", item.url) as response:
                    if response.status_code != 200:
                        raise AppError(
                            ErrorCode.MODEL_PROVIDER_ERROR,
                            f"下载 {item.filename} 失败（HTTP {response.status_code}）",
                            status_code=502,
                        )
                    with destination.open("wb") as handle:
                        async for chunk in response.aiter_bytes():
                            if not chunk:
                                continue
                            handle.write(chunk)
                            hasher.update(chunk)
                            completed += len(chunk)
                            on_progress(
                                PullProgress(
                                    status=f"downloading {item.filename}",
                                    percent=int(completed / total * 100),
                                    completed=completed,
                                    total=total,
                                )
                            )
                size = destination.stat().st_size
                if item.size_bytes and size != item.size_bytes:
                    raise AppError(
                        ErrorCode.MODEL_PROVIDER_ERROR,
                        f"{item.filename} 大小不符（期望 {item.size_bytes}，实际 {size}）",
                        status_code=502,
                    )
                if item.sha256 and hasher.hexdigest() != item.sha256:
                    raise AppError(
                        ErrorCode.MODEL_PROVIDER_ERROR,
                        f"{item.filename} 校验失败（SHA-256 不匹配）",
                        status_code=502,
                    )
        if target.exists():
            shutil.rmtree(target)
        staging.rename(target)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise

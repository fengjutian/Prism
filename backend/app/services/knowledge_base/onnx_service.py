"""Local ONNX embedding inference service.

The HTTP surface is intentionally independent of the download worker: models
may be downloaded through the catalog or placed on disk by the operator.
"""

from __future__ import annotations

import time

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.services.knowledge_base import onnx_catalog, onnx_embedding


def status() -> dict[str, object]:
    models = onnx_catalog.scan_models()
    usable = [model for model in models if model.usable]
    active = onnx_catalog.active_model_name()
    if not active and usable:
        active = usable[0].name
    return {
        "available": bool(usable),
        "active_model": active,
        "runtime": "onnxruntime+tokenizers",
        "models": [
            {
                "name": model.name,
                "directory": str(model.directory),
                "size_bytes": model.size_bytes,
                "active": model.name == active,
                "usable": model.usable,
                "problems": list(model.problems),
            }
            for model in models
        ],
    }


def embed_texts(texts: list[str], *, model_name: str = "") -> dict[str, object]:
    name = model_name.strip() or onnx_catalog.active_model_name()
    if not name:
        usable = [model for model in onnx_catalog.scan_models() if model.usable]
        if not usable:
            raise AppError(
                ErrorCode.MODEL_NOT_CONFIGURED,
                "没有可用的 ONNX 模型：请先下载或放置模型文件",
                status_code=424,
            )
        name = usable[0].name
    model_path, tokenizer_path = onnx_catalog.resolve_model(name)
    provider = onnx_embedding.build_onnx_provider(
        model_path=model_path,
        tokenizer_path=tokenizer_path,
        max_batch=int(settings.knowledge_onnx_max_batch),
        timeout_seconds=float(settings.knowledge_onnx_timeout_seconds),
    )
    started = time.perf_counter()
    vectors = provider.embed(texts)
    dimensions = len(vectors[0]) if vectors else 0
    return {
        "model": name,
        "dimension": dimensions,
        "elapsed_ms": max(0, int((time.perf_counter() - started) * 1000)),
        "vectors": vectors,
    }

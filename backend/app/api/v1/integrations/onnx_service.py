"""Independent local ONNX inference endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.api.deps import require_permission
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_POLICY, Principal
from app.services.knowledge_base import onnx_service

router = APIRouter(prefix="/api/v1/onnx", tags=["onnx"])


class OnnxServiceModelRead(BaseModel):
    name: str
    directory: str
    size_bytes: int
    active: bool
    usable: bool
    problems: list[str] = []


class OnnxServiceStatusRead(BaseModel):
    available: bool
    active_model: str
    runtime: str
    models: list[OnnxServiceModelRead] = []


class OnnxEmbeddingRequest(BaseModel):
    model: str = Field(default="", max_length=200)
    texts: list[str] = Field(min_length=1, max_length=32)


class OnnxEmbeddingResponse(BaseModel):
    model: str
    dimension: int
    elapsed_ms: int
    vectors: list[list[float]]


@router.get("/status", response_model=OnnxServiceStatusRead)
def onnx_status(
    _principal: Principal = Depends(require_permission(READ)),
):
    return OnnxServiceStatusRead.model_validate(onnx_service.status())


@router.post("/embeddings", response_model=OnnxEmbeddingResponse)
def onnx_embeddings(
    payload: OnnxEmbeddingRequest,
    _principal: Principal = Depends(require_permission(WRITE_POLICY)),
):
    texts = [text.strip() for text in payload.texts]
    if any(not text for text in texts):
        raise AppError(ErrorCode.VALIDATION_ERROR, "texts 不能包含空文本", status_code=422)
    if any(len(text) > 8000 for text in texts):
        raise AppError(ErrorCode.VALIDATION_ERROR, "单条文本不能超过 8000 字符", status_code=422)
    return OnnxEmbeddingResponse.model_validate(
        onnx_service.embed_texts(texts, model_name=payload.model)
    )

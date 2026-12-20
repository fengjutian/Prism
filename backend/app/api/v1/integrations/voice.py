"""Voice STT/TTS endpoints."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, File, Form, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.api.deps import require_permission
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_AGENTS, Principal
from app.services import voice

router = APIRouter(prefix="/api/v1/voice", tags=["voice"])


class VoiceStatusRead(BaseModel):
    configured: bool
    stt_configured: bool
    tts_configured: bool
    stt_model: str
    tts_model: str
    tts_voice: str


class VoiceSynthesizeRequest(BaseModel):
    text: str = Field(min_length=1, max_length=8000)
    voice: str = Field(default="", max_length=64)
    format: str = Field(default="mp3", max_length=10)


@router.get("/status", response_model=VoiceStatusRead)
def voice_status(
    _principal: Principal = Depends(require_permission(READ)),
):
    return VoiceStatusRead(
        configured=voice.configured(),
        stt_configured=voice.stt_configured(),
        tts_configured=voice.tts_configured(),
        stt_model=settings.voice_stt_model,
        tts_model=settings.voice_tts_model,
        tts_voice=settings.voice_tts_voice,
    )


@router.post("/transcribe")
async def voice_transcribe(
    file: UploadFile = File(...),
    language: str = Form(""),
    _principal: Principal = Depends(require_permission(WRITE_AGENTS)),
):
    data = await file.read()
    if len(data) > settings.voice_stt_max_bytes:
        raise AppError(ErrorCode.VALIDATION_ERROR, "音频超过体积上限", status_code=413)
    text = await _run_transcribe(
        data,
        filename=file.filename or "audio.wav",
        content_type=file.content_type or "application/octet-stream",
        language=language,
    )
    return {"text": text, "model": settings.voice_stt_model}


async def _run_transcribe(
    data: bytes,
    *,
    filename: str,
    content_type: str,
    language: str,
) -> str:
    return await asyncio.to_thread(
        voice.transcribe,
        data,
        filename=filename,
        content_type=content_type,
        language=language,
    )


@router.post("/synthesize")
def voice_synthesize(
    payload: VoiceSynthesizeRequest,
    _principal: Principal = Depends(require_permission(WRITE_AGENTS)),
):
    audio, suffix = voice.synthesize(
        payload.text,
        voice=payload.voice,
        response_format=payload.format,
    )
    fmt = payload.format.strip().lower() or "mp3"
    return Response(
        content=audio,
        media_type=voice.media_type(fmt),
        headers={
            "Content-Disposition": f'inline; filename="speech{suffix}"',
        },
    )

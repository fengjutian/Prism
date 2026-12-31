"""Voice STT/TTS endpoints."""

from __future__ import annotations

import asyncio
import contextlib
import json
import time

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    Query,
    Response,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.core import runtime_config
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_AGENTS, WRITE_POLICY, Principal
from app.db.session import get_db
from app.services import voice, voice_profiles
from app.services.identity.ws_auth import (
    authenticate_ws,
    close_code_for,
    origin_allowed,
    require_ws_permission,
)

router = APIRouter(prefix="/api/v1/voice", tags=["voice"])


class VoiceStatusRead(BaseModel):
    configured: bool
    stt_configured: bool
    tts_configured: bool
    stt_model: str
    tts_model: str
    tts_voice: str
    streaming_enabled: bool


class VoiceSynthesizeRequest(BaseModel):
    text: str = Field(min_length=1, max_length=8000)
    voice: str = Field(default="", max_length=64)
    voice_id: str = Field(default="", max_length=36)
    format: str = Field(default="mp3", max_length=10)


class VoiceProfileRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    provider_voice: str
    description: str
    language: str
    is_default: bool


class VoiceProfileWrite(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    provider_voice: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=500)
    language: str = Field(default="", max_length=20)
    is_default: bool = False


class VoiceProfileUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    provider_voice: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=500)
    language: str | None = Field(default=None, max_length=20)
    is_default: bool | None = None


@router.get("/providers")
def voice_providers(principal: Principal = Depends(require_permission(READ))):
    return [
        {
            "service": kind,
            "route": getattr(settings, f"voice_{kind}_route"),
            "primary": getattr(settings, f"voice_{kind}_model") if all(voice._provider(stt=kind == "stt")) else "",
            "backup": getattr(settings, f"voice_{kind}_backup_model")
            if all(getattr(settings, f"voice_{kind}_backup_{field}").strip() for field in ("base_url", "api_key"))
            else "",
            "editable": principal.can(WRITE_POLICY)
            and runtime_config.enabled()
            and not runtime_config.env_explicit(f"voice_{kind}_route"),
        }
        for kind in ("stt", "tts")
    ]


@router.get("/status", response_model=VoiceStatusRead)
def voice_status(
    _principal: Principal = Depends(require_permission(READ)),
):
    return VoiceStatusRead(
        configured=voice.configured(),
        stt_configured=voice.stt_configured(),
        tts_configured=voice.tts_configured(),
        stt_model=(voice.providers(True) or [("", "", settings.voice_stt_model)])[0][2],
        tts_model=(voice.providers(False) or [("", "", settings.voice_tts_model)])[0][2],
        tts_voice=settings.voice_tts_voice,
        streaming_enabled=bool(settings.voice_stream_enabled and voice.stt_configured()),
    )


@router.get("/voices", response_model=list[VoiceProfileRead])
def list_voice_profiles(
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    return voice_profiles.list_profiles(db)


@router.post("/voices", response_model=VoiceProfileRead, status_code=status.HTTP_201_CREATED)
def create_voice_profile(
    payload: VoiceProfileWrite,
    _principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    profile = voice_profiles.create_profile(
        db,
        name=payload.name,
        provider_voice=payload.provider_voice,
        description=payload.description,
        language=payload.language,
        is_default=payload.is_default,
    )
    db.commit()
    db.refresh(profile)
    return profile


@router.patch("/voices/{voice_id}", response_model=VoiceProfileRead)
def update_voice_profile(
    voice_id: str,
    payload: VoiceProfileUpdate,
    _principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    profile = voice_profiles.update_profile(db, voice_id, payload.model_dump(exclude_unset=True))
    db.commit()
    db.refresh(profile)
    return profile


@router.delete("/voices/{voice_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_voice_profile(
    voice_id: str,
    _principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    voice_profiles.delete_profile(db, voice_id)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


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
    db: Session = Depends(get_db),
):
    selected_voice = voice_profiles.resolve_voice(
        db,
        voice_id=payload.voice_id,
        voice=payload.voice,
    )
    audio, suffix = voice.synthesize(
        payload.text,
        voice=selected_voice,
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


@router.websocket("/stream")
async def voice_stream(
    websocket: WebSocket,
    token: str | None = Query(default=None),
    language: str = Query(default=""),
    db: Session = Depends(get_db),
):
    if not settings.voice_stream_enabled or not voice.stt_configured():
        await websocket.close(code=1008, reason="voice streaming disabled")
        return
    if not origin_allowed(websocket.headers.get("origin")):
        await websocket.close(code=1008, reason="bad origin")
        return
    try:
        principal = await authenticate_ws(token, db)
    except AppError as exc:
        await websocket.close(code=close_code_for(exc), reason="unauthorized")
        return
    try:
        require_ws_permission(principal, WRITE_AGENTS)
    except AppError as exc:
        await websocket.close(code=close_code_for(exc), reason="forbidden")
        return

    await websocket.accept()
    await websocket.send_json({"type": "ready", "model": settings.voice_stt_model})
    audio = bytearray()
    last_text = ""
    last_partial = 0.0
    stopped = False
    try:
        while True:
            message = await websocket.receive()
            if message.get("type") == "websocket.disconnect":
                break
            chunk = message.get("bytes")
            if chunk is not None:
                audio.extend(chunk)
                if len(audio) > settings.voice_stt_max_bytes:
                    await websocket.send_json(
                        {
                            "type": "error",
                            "code": ErrorCode.VALIDATION_ERROR,
                            "message": "音频超过体积上限",
                        }
                    )
                    await websocket.close(code=1008)
                    return
                now = time.monotonic()
                if now - last_partial >= max(0.2, settings.voice_stream_partial_interval_seconds):
                    last_partial = now
                    try:
                        text = await _run_transcribe(
                            bytes(audio),
                            filename="stream.webm",
                            content_type="audio/webm",
                            language=language,
                        )
                    except AppError as exc:
                        await websocket.send_json({"type": "error", "code": exc.code, "message": exc.message})
                        await websocket.close(code=1011)
                        return
                    if text != last_text:
                        last_text = text
                        await websocket.send_json({"type": "partial", "text": text})
                continue
            text_message = message.get("text")
            if text_message is None:
                continue
            try:
                event = json.loads(text_message)
            except ValueError:
                continue
            if isinstance(event, dict) and event.get("type") == "stop":
                stopped = True
                break
        if stopped:
            final_text = last_text
            if audio:
                try:
                    final_text = await _run_transcribe(
                        bytes(audio),
                        filename="stream.webm",
                        content_type="audio/webm",
                        language=language,
                    )
                except AppError as exc:
                    with contextlib.suppress(Exception):
                        await websocket.send_json({"type": "error", "code": exc.code, "message": exc.message})
                    return
            await websocket.send_json({"type": "final", "text": final_text})
    except WebSocketDisconnect:
        return

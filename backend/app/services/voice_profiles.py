"""Tenant-scoped TTS voice profiles."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.tenancy import current_tenant
from app.models.entities import VoiceProfile


def list_profiles(db: Session) -> list[VoiceProfile]:
    return list(
        db.scalars(
            select(VoiceProfile).order_by(VoiceProfile.is_default.desc(), VoiceProfile.name)
        ).all()
    )


def get_profile(db: Session, profile_id: str) -> VoiceProfile:
    profile = db.get(VoiceProfile, profile_id)
    if profile is None:
        raise AppError(ErrorCode.NOT_FOUND, "音色不存在", status_code=404)
    return profile


def _clear_default(db: Session, except_id: str | None = None) -> None:
    stmt = (
        update(VoiceProfile)
        .where(
            VoiceProfile.tenant_id == current_tenant(),
            VoiceProfile.is_default.is_(True),
        )
        .values(is_default=False)
    )
    if except_id:
        stmt = stmt.where(VoiceProfile.id != except_id)
    db.execute(stmt)


def _validate(name: str, provider_voice: str) -> tuple[str, str]:
    clean_name = name.strip()
    clean_voice = provider_voice.strip()
    if not clean_name:
        raise AppError(ErrorCode.VALIDATION_ERROR, "音色名称不能为空", status_code=422)
    if not clean_voice:
        raise AppError(ErrorCode.VALIDATION_ERROR, "provider voice 不能为空", status_code=422)
    return clean_name, clean_voice


def create_profile(
    db: Session,
    *,
    name: str,
    provider_voice: str,
    description: str = "",
    language: str = "",
    is_default: bool = False,
) -> VoiceProfile:
    clean_name, clean_voice = _validate(name, provider_voice)
    if is_default:
        _clear_default(db)
    elif not list_profiles(db):
        is_default = True
    profile = VoiceProfile(
        name=clean_name,
        provider_voice=clean_voice,
        description=description.strip(),
        language=language.strip(),
        is_default=is_default,
    )
    db.add(profile)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise AppError(ErrorCode.CONFLICT, f"音色名称已存在：{clean_name}", status_code=409) from None
    return profile


def update_profile(
    db: Session,
    profile_id: str,
    payload: dict[str, Any],
) -> VoiceProfile:
    profile = get_profile(db, profile_id)
    if "name" in payload or "provider_voice" in payload:
        name, provider_voice = _validate(
            str(payload.get("name", profile.name)),
            str(payload.get("provider_voice", profile.provider_voice)),
        )
        profile.name = name
        profile.provider_voice = provider_voice
    if "description" in payload:
        profile.description = str(payload["description"]).strip()
    if "language" in payload:
        profile.language = str(payload["language"]).strip()
    if "is_default" in payload:
        if bool(payload["is_default"]):
            _clear_default(db, except_id=profile.id)
        profile.is_default = bool(payload["is_default"])
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise AppError(ErrorCode.CONFLICT, "音色名称已存在", status_code=409) from None
    return profile


def delete_profile(db: Session, profile_id: str) -> None:
    profile = get_profile(db, profile_id)
    db.delete(profile)


def default_profile(db: Session) -> VoiceProfile | None:
    return db.scalar(
        select(VoiceProfile)
        .where(VoiceProfile.is_default.is_(True))
        .order_by(VoiceProfile.updated_at.desc())
    )


def resolve_voice(db: Session, *, voice_id: str = "", voice: str = "") -> str:
    if voice_id:
        return get_profile(db, voice_id).provider_voice
    if voice.strip():
        return voice.strip()
    profile = default_profile(db)
    return profile.provider_voice if profile is not None else settings.voice_tts_voice

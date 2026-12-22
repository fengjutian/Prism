"""Guided bot creation for IM channels.

The scan-to-create flow uses ``lark_oapi.register_app`` when that optional
dependency is installed. Without it, the same session returns the manual
Feishu/Lark setup URL and can still complete with app credentials. Sessions
are process-local (like Octop's QR registration sessions) and expire quickly.
"""

from __future__ import annotations

import importlib.util
import threading
import time
import uuid
from dataclasses import dataclass, field
from functools import partial
from importlib import import_module
from io import BytesIO
from typing import Any

from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.core.tenancy import current_tenant
from app.models.entities import Channel
from app.services.channels import service as channel_service

_load_lark_oapi = partial(import_module, "lark_oapi")
_load_qrcode = partial(import_module, "qrcode")


SESSION_TTL_SECONDS = 15 * 60
_FEISHU_SETUP_URL = "https://open.feishu.cn/app"
_FEISHU_STEPS = (
    "打开飞书开放平台，创建企业自建应用并启用机器人能力。",
    "复制 App ID / App Secret，配置事件订阅与回调地址。",
    "填写 Encrypt Key、Verification Token，然后在此完成渠道创建。",
)


@dataclass
class BotCreatorSession:
    id: str
    platform: str
    status: str
    created_at: float
    expires_at: float
    qr_url: str = ""
    expire_in: int = 0
    error: str = ""
    app_id: str = ""
    app_secret: str = ""
    channel_id: str = ""
    agent_id: str = ""
    tenant_id: str = ""
    events: list[str] = field(default_factory=list)
    cancel_event: threading.Event = field(default_factory=threading.Event, repr=False)


_sessions: dict[str, BotCreatorSession] = {}
_lock = threading.Lock()


def qr_available() -> bool:
    return importlib.util.find_spec("lark_oapi") is not None


def list_providers() -> list[dict[str, Any]]:
    return [
        {
            "platform": "feishu",
            "label": "飞书 / Lark 机器人",
            "qr_available": qr_available(),
            "manual_required": not qr_available(),
            "setup_url": _FEISHU_SETUP_URL,
            "steps": list(_FEISHU_STEPS),
        }
    ]


def _cleanup(now: float | None = None) -> None:
    current = now or time.time()
    expired = [key for key, value in _sessions.items() if value.expires_at <= current]
    for key in expired:
        session = _sessions.pop(key, None)
        if session is not None:
            session.cancel_event.set()


def _snapshot(session: BotCreatorSession) -> dict[str, Any]:
    return {
        "id": session.id,
        "platform": session.platform,
        "status": session.status,
        "qr_url": session.qr_url,
        "expire_in": session.expire_in,
        "error": session.error,
        "app_id": session.app_id,
        "has_app_secret": bool(session.app_secret),
        "channel_id": session.channel_id,
        "events": list(session.events[-20:]),
        "setup_url": _FEISHU_SETUP_URL,
        "steps": list(_FEISHU_STEPS),
    }


def _set_status(session: BotCreatorSession, status: str, message: str = "") -> None:
    with _lock:
        session.status = status
        if message:
            session.events.append(message)


def _start_qr_session(session: BotCreatorSession, platform: str) -> None:
    try:
        lark = _load_lark_oapi()
    except ImportError:
        _set_status(session, "manual_required", "lark-oapi 未安装，改为手动创建")
        return

    def on_qr_code(info: dict[str, Any]) -> None:
        with _lock:
            session.qr_url = str(info.get("url") or "")
            session.expire_in = int(info.get("expire_in") or 0)
            session.status = "waiting_scan"
            session.events.append("等待扫码确认")

    def on_status_change(info: dict[str, Any]) -> None:
        status = str(info.get("status") or "")
        if status in {"polling", "slow_down"}:
            _set_status(session, "waiting_scan", status)

    try:
        result = lark.register_app(
            on_qr_code=on_qr_code,
            on_status_change=on_status_change,
            source="prism",
            domain="https://accounts.feishu.cn" if platform == "feishu" else "https://accounts.larksuite.com",
            lark_domain="https://accounts.larksuite.com",
            app_preset={"desc": "Prism bot"},
            cancel_event=session.cancel_event,
        )
        if not isinstance(result, dict):
            raise RuntimeError("register_app returned no credentials")
        app_id = str(result.get("client_id") or "")
        app_secret = str(result.get("client_secret") or "")
        if not app_id or not app_secret:
            raise RuntimeError("register_app returned empty credentials")
        with _lock:
            session.app_id = app_id
            session.app_secret = app_secret
            session.status = "created"
            session.events.append("机器人应用已创建")
    except Exception as exc:  # noqa: BLE001 - 失败原因要回给前端
        with _lock:
            session.status = "failed"
            session.error = str(exc)[:500]
            session.events.append("创建失败")


def start_session(
    platform: str = "feishu",
    *,
    agent_id: str = "",
    tenant_id: str = "",
) -> dict[str, Any]:
    clean = (platform or "feishu").strip().lower()
    if clean not in {"feishu", "lark"}:
        raise AppError(ErrorCode.VALIDATION_ERROR, "不支持的机器人平台", status_code=422)
    now = time.time()
    session = BotCreatorSession(
        id=uuid.uuid4().hex,
        platform="feishu",
        status="manual_required" if not qr_available() else "starting",
        created_at=now,
        expires_at=now + SESSION_TTL_SECONDS,
        agent_id=agent_id,
        tenant_id=tenant_id,
    )
    with _lock:
        _cleanup(now)
        _sessions[session.id] = session
    if qr_available():
        thread = threading.Thread(
            target=_start_qr_session,
            args=(session, clean),
            daemon=True,
            name=f"bot-creator-{session.id[:8]}",
        )
        thread.start()
    return _snapshot(session)


def get_session(
    session_id: str,
    *,
    agent_id: str = "",
    tenant_id: str = "",
) -> dict[str, Any]:
    now = time.time()
    with _lock:
        _cleanup(now)
        session = _sessions.get(session_id)
        if session is None:
            raise AppError(ErrorCode.NOT_FOUND, "机器人创建会话不存在或已过期", status_code=404)
        if (agent_id and session.agent_id != agent_id) or (tenant_id and session.tenant_id != tenant_id):
            raise AppError(ErrorCode.NOT_FOUND, "机器人创建会话不存在或已过期", status_code=404)
        return _snapshot(session)


def qr_png(text: str) -> bytes:
    if not text.strip():
        raise AppError(ErrorCode.VALIDATION_ERROR, "二维码内容不能为空", status_code=422)
    try:
        qrcode = _load_qrcode()
    except ImportError:
        raise AppError(
            ErrorCode.INTERNAL_ERROR,
            "服务端未安装 qrcode，无法生成扫码图片",
            status_code=503,
        ) from None
    image = qrcode.make(text.strip())
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def session_qr_png(
    session_id: str,
    *,
    agent_id: str = "",
    tenant_id: str = "",
) -> bytes:
    with _lock:
        _cleanup()
        session = _sessions.get(session_id)
        if session is None:
            raise AppError(ErrorCode.NOT_FOUND, "机器人创建会话不存在或已过期", status_code=404)
        if (agent_id and session.agent_id != agent_id) or (tenant_id and session.tenant_id != tenant_id):
            raise AppError(ErrorCode.NOT_FOUND, "机器人创建会话不存在或已过期", status_code=404)
        qr_url = session.qr_url
    if not qr_url:
        raise AppError(ErrorCode.CONFLICT, "扫码链接尚未生成", status_code=409)
    return qr_png(qr_url)


def complete_channel(
    db: Session,
    session_id: str,
    *,
    agent_id: str,
    name: str,
    enabled: bool,
    encrypt_key: str,
    verification_token: str,
    app_id: str = "",
    app_secret: str = "",
    actor: str,
) -> Channel:
    with _lock:
        _cleanup()
        session = _sessions.get(session_id)
        if session is None:
            raise AppError(ErrorCode.NOT_FOUND, "机器人创建会话不存在或已过期", status_code=404)
        if (session.agent_id and session.agent_id != agent_id) or (
            session.tenant_id and session.tenant_id != current_tenant()
        ):
            raise AppError(ErrorCode.NOT_FOUND, "机器人创建会话不存在或已过期", status_code=404)
        resolved_id = app_id.strip() or session.app_id
        resolved_secret = app_secret.strip() or session.app_secret
    if not resolved_id or not resolved_secret:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "缺少 app_id / app_secret：请完成扫码创建或手动填写",
            status_code=422,
        )
    channel = channel_service.create_channel(
        db,
        agent_id=agent_id,
        kind="feishu",
        name=name,
        config={
            "app_id": resolved_id,
            "app_secret": resolved_secret,
            "encrypt_key": encrypt_key,
            "verification_token": verification_token,
        },
        enabled=enabled,
        actor=actor,
    )
    with _lock:
        session.channel_id = channel.id
        session.status = "completed"
        session.events.append("渠道已创建")
    return channel

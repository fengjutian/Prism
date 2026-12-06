"""L2 独立网关进程的内部接口。

这些接口只给 `prism-gateway serve` 用，不挂公网路由，也不进 OpenAPI：

- `GET  /api/v1/internal/channels/{id}`：渠道配置（含解密凭据）
- `POST /api/v1/internal/channels/{id}/messages`：入站消息 → 会话 → Agent → 回复
- `POST /api/v1/internal/channels/{id}/events/{event_id}`：回写投递状态

鉴权不是用户身份，而是网关进程的服务凭据 + 请求体 HMAC。时间窗默认 60 秒，
服务凭据为空时整组接口返回 404——默认部署仍然走 L1 进程内调度。
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import time
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from prism_gateway import get_channel_class
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.tenancy import reset_tenant, set_tenant
from app.db.session import get_db
from app.models.entities import ChannelEvent
from app.services.channels import config as config_service
from app.services.channels.core import handle_inbound, session_channel_name, unsupported_reply
from app.services.channels.webhook import load_public_channel, mark_event

router = APIRouter(prefix="/api/v1/internal", tags=["internal"], include_in_schema=False)

_HEADER_TIMESTAMP = "X-Gateway-Timestamp"
_HEADER_SIGNATURE = "X-Gateway-Signature"


async def require_gateway_service(request: Request, response: Response) -> None:
    """服务凭据 + HMAC(method + path + timestamp + body)。

    **路径与方法也进签名**：只签 body 的话，同一份 body 在 60 秒内可以被换到
    另一个路径（例如把渠道 A 的配置请求改成渠道 B），服务凭据就退化成
    “只要拿到一份合法请求就能横向移动”。

    时间窗默认 60 秒；轮换期同时接受 `CHANNEL_GATEWAY_SERVICE_KEY` 与
    `CHANNEL_GATEWAY_SERVICE_KEY_PREVIOUS` 两把。签名错与过期都回 401，
    不区分具体是哪把钥匙，避免探测。
    """
    keys = [
        value.strip()
        for value in (
            settings.channel_gateway_service_key,
            settings.channel_gateway_service_key_previous,
        )
        if value.strip()
    ]
    if not keys:
        # 没配置服务凭据时，内部接口视为不存在。
        raise HTTPException(status_code=404, detail="Not Found")
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    timestamp = request.headers.get(_HEADER_TIMESTAMP) or ""
    signature = request.headers.get(_HEADER_SIGNATURE) or ""
    try:
        ts = int(timestamp)
    except ValueError as exc:
        raise HTTPException(status_code=401, detail="网关签名时间戳非法") from exc
    if abs(time.time() - ts) > settings.channel_gateway_service_skew_seconds:
        raise HTTPException(status_code=401, detail="网关签名已过期")
    body = await request.body()
    if len(body) > settings.channel_gateway_internal_max_bytes:
        raise HTTPException(status_code=413, detail="网关请求体超过上限")
    canonical = f"{request.method}\n{request.url.path}\n{timestamp}\n".encode() + body
    expected = [
        hmac.new(key.encode("utf-8"), canonical, hashlib.sha256).hexdigest()
        for key in keys
    ]
    if not any(hmac.compare_digest(item, signature) for item in expected):
        raise HTTPException(status_code=401, detail="网关签名校验失败")


class GatewayChannelConfig(BaseModel):
    id: str
    kind: str
    name: str
    agent_id: str
    config: dict[str, Any]


class GatewayImage(BaseModel):
    media_type: Literal["image/png", "image/jpeg", "image/webp"]
    data_base64: str = Field(min_length=1)
    filename: str = ""


class GatewayMessage(BaseModel):
    event_id: str = Field(min_length=1, max_length=200)
    external_user_id: str = Field(min_length=1, max_length=120)
    text: str = ""
    unsupported_parts: list[str] = Field(default_factory=list)
    display_name: str | None = None
    is_group: bool = False
    mentioned: bool = True
    images: list[GatewayImage] = Field(default_factory=list, max_length=4)


class GatewayMessageResult(BaseModel):
    duplicate: bool = False
    ignored: bool = False
    reply: str = ""
    conversation_id: str | None = None
    run_id: str | None = None


class GatewayEvent(BaseModel):
    status: Literal["succeeded", "failed", "delivery_failed"]
    error: str = ""
    conversation_id: str | None = None
    run_id: str | None = None


def _channel_or_404(db: Session, channel_id: str):
    channel = load_public_channel(db, channel_id)
    if not channel.enabled:
        raise HTTPException(status_code=404, detail="渠道不存在")
    return channel


@router.get("/channels/{channel_id}", response_model=GatewayChannelConfig)
def gateway_channel_config(
    channel_id: str,
    db: Session = Depends(get_db),
    _: None = Depends(require_gateway_service),
):
    channel = _channel_or_404(db, channel_id)
    channel_class = get_channel_class(channel.kind)
    config = config_service.decrypt(
        channel.tenant_id,
        channel.id,
        channel.config_json,
        secret_fields=channel_class.secret_fields,
    )
    return GatewayChannelConfig(
        id=channel.id,
        kind=channel.kind,
        name=channel.name,
        agent_id=channel.agent_id,
        config=config,
    )


@router.post("/channels/{channel_id}/messages", response_model=GatewayMessageResult)
async def gateway_message(
    channel_id: str,
    payload: GatewayMessage,
    db: Session = Depends(get_db),
    _: None = Depends(require_gateway_service),
):
    channel = _channel_or_404(db, channel_id)
    token = set_tenant(channel.tenant_id)
    try:
        record = ChannelEvent(
            channel_id=channel.id,
            event_id=payload.event_id[:200],
            status="received",
        )
        db.add(record)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            return GatewayMessageResult(duplicate=True)

        text = payload.text.strip()
        if payload.is_group and not payload.mentioned and settings.channel_group_activation == "mention":
            return GatewayMessageResult(ignored=True)

        image_urls: list[str] = []
        if settings.channel_media_enabled:
            for image in payload.images:
                try:
                    raw = base64.b64decode(image.data_base64, validate=True)
                except (binascii.Error, ValueError):
                    continue
                if len(raw) > settings.channel_media_max_bytes:
                    continue
                image_urls.append(f"data:{image.media_type};base64,{image.data_base64}")

        if not text and not image_urls and payload.unsupported_parts:
            return GatewayMessageResult(reply=unsupported_reply(tuple(payload.unsupported_parts)))
        if not text and not image_urls:
            raise HTTPException(status_code=422, detail="消息正文为空")

        conversation, run_id, reply = await handle_inbound(
            db,
            agent_id=channel.agent_id,
            text=text,
            external_user_id=payload.external_user_id,
            channel=session_channel_name(channel.kind, channel.id),
            channel_id=channel.id,
            image_urls=tuple(image_urls),
        )
        return GatewayMessageResult(
            reply=reply,
            conversation_id=conversation.id,
            run_id=run_id,
        )
    finally:
        reset_tenant(token)


@router.post("/channels/{channel_id}/events/{event_id}")
def gateway_event(
    channel_id: str,
    event_id: str,
    payload: GatewayEvent,
    db: Session = Depends(get_db),
    _: None = Depends(require_gateway_service),
):
    channel = _channel_or_404(db, channel_id)
    mark_event(
        channel.tenant_id,
        channel.id,
        event_id,
        status=payload.status,
        error=payload.error,
        conversation_id=payload.conversation_id,
        run_id=payload.run_id,
        audit=True,
    )
    return {"ok": True}

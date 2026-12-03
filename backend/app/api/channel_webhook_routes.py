"""公开渠道回调（无 API Key）。

平台只认 URL 与签名，不认我们的 API Key。安全性由各适配器的验签/解密保证；
渠道 id 是不可猜的 UUID，但仍然只作为「定位配置」用，不当作认证。
"""

from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Depends, Request
from fastapi.responses import PlainTextResponse
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.services.channels.webhook import ingest_webhook, verify_channel

# 平台回调都很小；超过 1 MiB 基本是扫描或误配置。
MAX_CALLBACK_BYTES = 1024 * 1024

router = APIRouter(prefix="/api/v1", tags=["channels"])


@router.get(
    "/channels/{channel_id}/webhook",
    response_class=PlainTextResponse,
    summary="渠道 URL 验证（企业微信 / 微信公众号）",
)
def verify_channel_url(
    channel_id: str,
    request: Request,
    db: Session = Depends(get_db),
):
    """按平台要求返回明文 echostr；签名不对返回 403。"""
    challenge = verify_channel(
        db,
        channel_id,
        query=request.query_params,
        headers=request.headers,
    )
    return PlainTextResponse(challenge.body, media_type=challenge.media_type)


@router.post(
    "/channels/{channel_id}/webhook",
    response_class=PlainTextResponse,
    summary="渠道消息回调（钉钉 / 企业微信 / 微信公众号）",
)
async def receive_channel_message(
    channel_id: str,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    """验签 → 去重 → 立即 200；Agent 在后台跑，回复走主动推送。"""
    body = await request.body()
    if len(body) > MAX_CALLBACK_BYTES:
        return PlainTextResponse("payload too large", status_code=413)
    ack = await ingest_webhook(
        db,
        channel_id,
        headers=request.headers,
        query=request.query_params,
        body=body,
        background_tasks=background_tasks,
    )
    return PlainTextResponse(ack.body, status_code=ack.status_code, media_type=ack.media_type)

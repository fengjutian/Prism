"""独立进程形态：平台回调 → 网关进程 → 宿主内部接口。"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import PlainTextResponse

from prism_gateway import (
    Admission,
    BusyError,
    ChannelManager,
    GatewayError,
    InboundMessage,
    MessageEvent,
    build,
)
from prism_gateway.server.backend import BackendClient, BackendError
from prism_gateway.server.config import ServerSettings
from prism_gateway.server.media import download_images

logger = logging.getLogger(__name__)

MAX_CALLBACK_BYTES = 1024 * 1024


def _safe_error(exc: BaseException) -> str:
    if isinstance(exc, GatewayError | BackendError):
        return f"{type(exc).__name__}: {exc}"[:500]
    return type(exc).__name__[:500]


def _status_for(exc: GatewayError) -> int:
    return exc.status_code


async def _process_event(
    manager: ChannelManager,
    backend: BackendClient,
    channel_id: str,
    message: InboundMessage,
    admission: Admission,
    *,
    media_max_bytes: int = 10 * 1024 * 1024,
) -> None:
    """后台跑 Agent 并把回复发出去；状态回写宿主。"""
    context: dict[str, str] = {}

    async def processor(inbound: InboundMessage):
        images = await download_images(
            manager.get(channel_id),
            inbound,
            max_bytes=media_max_bytes,
        )
        payload = {
            "event_id": inbound.event_id,
            "external_user_id": inbound.external_user_id,
            "text": inbound.text,
            "unsupported_parts": list(inbound.unsupported_parts),
            "is_group": inbound.subject.is_group,
            "mentioned": bool(inbound.subject.metadata.get("mentioned", True)),
            "display_name": inbound.subject.display_name,
            "images": images,
        }
        try:
            result = await backend.post_message(channel_id, payload)
        except BackendError as exc:
            yield MessageEvent.error(_safe_error(exc))
            return
        except Exception as exc:  # noqa: BLE001 - 处理器不能把网关进程带崩
            logger.exception("gateway message processing failed")
            yield MessageEvent.error(_safe_error(exc))
            return
        if result.get("duplicate"):
            yield MessageEvent.completed()
            return
        if result.get("ignored"):
            yield MessageEvent.completed()
            return
        if result.get("conversation_id"):
            context["conversation_id"] = str(result["conversation_id"])
        if result.get("run_id"):
            context["run_id"] = str(result["run_id"])
        yield MessageEvent.text(str(result.get("reply") or ""))
        yield MessageEvent.completed()

    result = await manager.run(admission, message, processor)
    base = {
        "conversation_id": context.get("conversation_id"),
        "run_id": context.get("run_id"),
    }
    if not result.ok:
        try:
            await backend.event(
                channel_id,
                message.event_id,
                {"status": "failed", "error": result.error, **base},
            )
        except BackendError:
            logger.warning("gateway event report failed", extra={"fields": {"channel_id": channel_id}})
        return

    try:
        await manager.deliver(message, result.reply)
    except Exception as exc:  # noqa: BLE001 - 投递失败要写状态，但不能把进程带崩
        logger.warning(
            "gateway delivery failed",
            extra={"fields": {"channel_id": channel_id, "error_type": type(exc).__name__}},
        )
        try:
            await backend.event(
                channel_id,
                message.event_id,
                {"status": "delivery_failed", "error": _safe_error(exc), **base},
            )
        except BackendError:
            logger.warning("gateway event report failed", extra={"fields": {"channel_id": channel_id}})
        return

    try:
        await backend.event(channel_id, message.event_id, {"status": "succeeded", **base})
    except BackendError:
        logger.warning("gateway event report failed", extra={"fields": {"channel_id": channel_id}})


def create_app(
    settings: ServerSettings,
    *,
    backend: BackendClient | None = None,
    manager: ChannelManager | None = None,
) -> FastAPI:
    client = backend or BackendClient(
        settings.backend_url,
        settings.service_key,
        timeout_seconds=settings.backend_timeout_seconds,
    )
    channel_manager = manager or ChannelManager(
        timeout_seconds=settings.message_timeout_seconds,
        max_inflight=settings.max_inflight,
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        yield
        await channel_manager.shutdown()
        await client.aclose()

    app = FastAPI(title="prism-gateway", lifespan=lifespan)
    app.state.backend = client
    app.state.manager = channel_manager

    async def _channel(channel_id: str):
        try:
            spec = await client.channel(channel_id)
        except BackendError as exc:
            raise HTTPException(status_code=exc.status_code, detail="渠道不存在或不可用") from exc
        try:
            return build(
                str(spec["kind"]),
                dict(spec["config"]),
                channel_id=str(spec["id"]),
                label=str(spec.get("name") or ""),
            )
        except GatewayError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    @app.get("/healthz", include_in_schema=False)
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/channels/{channel_id}/webhook", include_in_schema=False)
    async def verify(channel_id: str, request: Request):
        channel = await _channel(channel_id)
        try:
            challenge = channel.verify(query=request.query_params, headers=request.headers)
        except GatewayError as exc:
            raise HTTPException(status_code=_status_for(exc), detail=exc.message) from exc
        if challenge is None:
            raise HTTPException(status_code=404, detail="该渠道不支持 URL 验证")
        return PlainTextResponse(challenge.body, media_type=challenge.media_type)

    @app.post("/channels/{channel_id}/webhook", include_in_schema=False)
    async def receive(channel_id: str, request: Request, background_tasks: BackgroundTasks):
        body = await request.body()
        if len(body) > MAX_CALLBACK_BYTES:
            return PlainTextResponse("payload too large", status_code=413)
        channel = await _channel(channel_id)
        try:
            verification = channel.verify_callback(headers=request.headers, body=body)
            if verification is not None:
                return PlainTextResponse(
                    verification.body,
                    status_code=verification.status_code,
                    media_type=verification.media_type,
                )
            message = channel.parse_inbound(
                headers=request.headers,
                query=request.query_params,
                body=body,
            )
        except GatewayError as exc:
            raise HTTPException(status_code=_status_for(exc), detail=exc.message) from exc
        ack = channel.ack()
        if message is None:
            return PlainTextResponse(ack.body, status_code=ack.status_code, media_type=ack.media_type)

        channel_manager.attach(channel)
        try:
            admission = channel_manager.admission(channel_id)
        except BusyError as exc:
            raise HTTPException(
                status_code=503,
                detail="渠道消息处理已满，请稍后重试",
                headers={"Retry-After": "1"},
            ) from exc
        background_tasks.add_task(
            _process_event,
            channel_manager,
            client,
            channel_id,
            message,
            admission,
            media_max_bytes=settings.media_max_bytes,
        )
        return PlainTextResponse(ack.body, status_code=ack.status_code, media_type=ack.media_type)

    return app

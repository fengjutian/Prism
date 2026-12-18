"""WebSocket 网关：一条双向长连接层，前端可以用它取代 SSE。

两个端点：

- `WS /api/v1/ws/stream?token=<凭据>&conversation_id=<id>`
  ——发消息 + 收事件的主通道；
- `WS /api/v1/ws/runs/{run_id}/events?token=<凭据>&after=<游标>`
  ——订阅**已存在**的运行（带 `after` 能拿到已落库事件）。

## 三件必须自己做、不能指望中间件的事

1. **租户 contextvar**：`app/api/middleware.py` 的 `RequestContextMiddleware`
   是纯 ASGI，`scope["type"] != "http"` 直接透传 → WS 没有租户落地，
   也没有 reset。**忘了 reset 会跨租户串数据**，这是本模块最大的坑。
2. **request_id 与访问日志**：同样没有中间件代劳。
3. **Origin 校验**：`CORSMiddleware` 只管 http scope → WS 握手不受 CORS 保护，
   必须自己校验 `Origin`（见 `app/services/identity/ws_auth.py`）。

## 帧格式

服务端 → 客户端：**平铺**，与 SSE 的事件字典一致，只多一个 `seq`：

    {"type": "delta", "text": "你好", "seq": 3}

前端只需把「从 SSE 文本帧解析 type」换成「从 WS JSON 帧读 type」。

客户端 → 服务端：

    {"type": "message", "content": "你好", "mode": "ask"}

## 凭据为什么只能走 query

浏览器的 `WebSocket` API **不能自定义请求头** → 只剩 query token 或子协议。
query token 会进 access log 与浏览器历史，泄漏面见
`docs/features/integrations/ws-gateway.md`。
"""

from __future__ import annotations

import contextlib
import json
import logging
import time
from typing import Any

from fastapi import APIRouter, Depends, Query, WebSocket, WebSocketDisconnect
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.api.v1.integrations.ws_observability import _log_connection, _ws_context
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_AGENTS
from app.db.session import get_db
from app.models.entities import Agent, Conversation, Run
from app.schemas.dto import MessageCreate
from app.services.conversations.chat_attachments import prepare_message_content
from app.services.execution.run_stream import new_run_id, replay_run_events, start_run_stream
from app.services.governance import abac
from app.services.governance.rate_limit import enforce_run_quota
from app.services.identity.ws_auth import (
    WS_CLOSE_NOT_FOUND,
    WS_CLOSE_POLICY,
    authenticate_ws,
    close_code_for,
    origin_allowed,
    require_ws_permission,
)
from app.services.model_providers.model_connection import require_vision_route

logger = logging.getLogger(__name__)


def _require_conversation_read(db, principal, conversation) -> None:
    """WS 帧里反复出现的同一处鉴权；抽出来，避免三份重复。

    除了「读得到会话」，还要「用得了它背后的 Agent」——否则被资源级授权
    拒绝的人只要拿到 conversation_id，就能从 WS 驱动受限 Agent。
    """
    abac.enforce(db, principal, action="read", resource_type="conversation", resource=conversation)
    agent = db.get(Agent, conversation.agent_id) if conversation.agent_id else None
    if agent is not None:
        abac.enforce_agent_use(db, principal, agent=agent)


router = APIRouter(prefix="/api/v1", tags=["ws"])

# 关闭原因（RFC 6455 限制在 123 字节内，这里一律用短 ASCII）。
_REASON_DISABLED = "websocket disabled"
_REASON_BAD_ORIGIN = "origin not allowed"
_REASON_UNAUTHORIZED = "unauthorized"
_REASON_FORBIDDEN = "forbidden"
_REASON_NOT_FOUND = "not found"


class _FrameWriter:
    """把事件写成 WS 帧。

    `seq` 的口径由 `use_event_seq` 决定：

    - 主通道用**连接内自增**——增量文本不落库，没有全局序号可用；
    - 回放通道用**落库序号**——与 `after` 游标同一口径。
    """

    def __init__(self, websocket: WebSocket, *, use_event_seq: bool = False) -> None:
        self._websocket = websocket
        self._use_event_seq = use_event_seq
        self._seq = 0

    async def send(self, event: dict[str, Any]) -> bool:
        """写一帧。返回 False 表示客户端已经走了。"""
        if self._use_event_seq and "seq" in event:
            frame = dict(event)
        else:
            self._seq += 1
            frame = {**event, "seq": self._seq}
        try:
            await self._websocket.send_text(json.dumps(frame, ensure_ascii=False, default=str))
        except Exception:
            # 客户端断开时各服务器抛的异常不一样：WebSocketDisconnect、
            # RuntimeError、anyio 的 BrokenResourceError……这里一律按断开处理。
            logger.debug("ws send failed: client gone", exc_info=True)
            return False
        return True


async def _reject(websocket: WebSocket, code: int, reason: str) -> None:
    """握手前拒绝：关掉连接，不抛异常。"""
    with contextlib.suppress(Exception):
        await websocket.close(code=code, reason=reason)


@router.websocket("/ws/stream")
async def ws_stream(
    websocket: WebSocket,
    token: str | None = Query(default=None),
    conversation_id: str = Query(...),
    db: Session = Depends(get_db),
) -> None:
    """发消息 + 收事件的主通道。

    客户端发 `{"type": "message", "content": "..."}`，服务端把这次运行的
    事件逐帧回吐（`run.started` / `delta` / `tool.call` / `completed` / `error`）。

    **断开只退订、不取消运行**（沿用现有 SSE 语义）：连接断了这次运行照样
    跑完并落库，之后可用 `/runs/{id}/events/stream` 回放。
    """
    started = time.perf_counter()
    if not settings.ws_enabled:
        await _reject(websocket, WS_CLOSE_POLICY, _REASON_DISABLED)
        _log_connection("/api/v1/ws/stream", "disabled", started)
        return
    if not origin_allowed(websocket.headers.get("origin")):
        await _reject(websocket, WS_CLOSE_POLICY, _REASON_BAD_ORIGIN)
        _log_connection("/api/v1/ws/stream", "bad_origin", started)
        return

    async with _ws_context():
        try:
            principal = await authenticate_ws(token, db)
        except AppError as exc:
            await _reject(websocket, close_code_for(exc), _REASON_UNAUTHORIZED)
            _log_connection("/api/v1/ws/stream", "unauthorized", started)
            return
        try:
            require_ws_permission(principal, WRITE_AGENTS)
        except AppError as exc:
            await _reject(websocket, close_code_for(exc), _REASON_FORBIDDEN)
            _log_connection("/api/v1/ws/stream", "forbidden", started)
            return

        # 跨租户会话在这里就是「不存在」——ORM 租户过滤让 db.get 查不到，
        # 不泄露「该 id 是否存在」。
        conversation = db.get(Conversation, conversation_id)
        if conversation is None:
            await _reject(websocket, WS_CLOSE_NOT_FOUND, _REASON_NOT_FOUND)
            _log_connection("/api/v1/ws/stream", "not_found", started)
            return
        try:
            _require_conversation_read(db, principal, conversation)
        except AppError as exc:
            await _reject(websocket, close_code_for(exc), _REASON_FORBIDDEN)
            _log_connection("/api/v1/ws/stream", "forbidden", started)
            return

        await websocket.accept()
        writer = _FrameWriter(websocket)
        status = "closed"
        try:
            while True:
                message = await websocket.receive()
                if message["type"] == "websocket.disconnect":
                    raise WebSocketDisconnect(message.get("code", 1000))
                raw = message.get("text")
                if raw is None:
                    if not await writer.send(
                        {
                            "type": "error",
                            "code": ErrorCode.VALIDATION_ERROR,
                            "message": "只接受文本帧",
                        }
                    ):
                        break
                    continue

                frame = _parse_client_frame(raw)
                if frame is None:
                    if not await writer.send(
                        {
                            "type": "error",
                            "code": ErrorCode.VALIDATION_ERROR,
                            "message": "帧不是合法的 JSON 对象",
                        }
                    ):
                        break
                    continue

                kind = frame.get("type", "message")
                if kind != "message":
                    if not await writer.send(
                        {
                            "type": "error",
                            "code": ErrorCode.VALIDATION_ERROR,
                            "message": f"不支持的帧类型：{kind}",
                        }
                    ):
                        break
                    continue

                try:
                    payload = MessageCreate.model_validate(
                        {
                            "content": frame.get("content", ""),
                            "attachments": frame.get("attachments") or [],
                            "artifact_ids": frame.get("artifact_ids", []),
                            "mode": frame.get("mode"),
                        }
                    )
                except ValidationError as exc:
                    if not await writer.send(
                        {
                            "type": "error",
                            "code": ErrorCode.VALIDATION_ERROR,
                            "message": _first_message(exc),
                        }
                    ):
                        break
                    continue

                try:
                    _require_conversation_read(db, principal, conversation)
                    enforce_run_quota(db, principal.key_id)
                except AppError as exc:
                    if not await writer.send({"type": "error", "code": exc.code, "message": exc.message}):
                        break
                    continue

                try:
                    prepared = await prepare_message_content(payload, db=db, conversation_id=conversation.id)
                    if prepared.image_urls and conversation.agent_id:
                        agent = db.get(Agent, conversation.agent_id)
                        if agent is not None:
                            # 会话级模型覆盖优先：校验的必须是这一轮真正要用的模型
                            require_vision_route(conversation.model or agent.model)
                except AppError as exc:
                    # 附件不合法、模型不支持图片……都是这一条消息的问题，
                    # 不该把整条连接打死。
                    if not await writer.send({"type": "error", "code": exc.code, "message": exc.message}):
                        break
                    continue

                run_id = new_run_id()
                alive = True
                # 显式 aclose：跳出 async for 不会立刻关闭生成器，
                # 不关的话退订要等到 GC 才发生。
                stream = start_run_stream(
                    conversation_id=conversation_id,
                    user_content=prepared.content,
                    principal_key_id=principal.key_id,
                    run_id=run_id,
                    mode=payload.mode,
                    image_urls=prepared.image_urls,
                    attachments=prepared.attachments,
                )
                try:
                    async for event in stream:
                        if not await writer.send(event):
                            alive = False
                            break
                finally:
                    await stream.aclose()
                if not alive:
                    break
        except WebSocketDisconnect:
            # 客户端断开：只退订，运行继续跑完。
            status = "disconnected"
        finally:
            with contextlib.suppress(Exception):
                await websocket.close(code=1000)
            _log_connection("/api/v1/ws/stream", status, started)


@router.websocket("/ws/runs/{run_id}/events")
async def ws_run_events(
    websocket: WebSocket,
    run_id: str,
    token: str | None = Query(default=None),
    after: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> None:
    """订阅已存在的运行：回放已落库事件，并跟随到终态。

    游标 `after` 与 SSE 的 `/runs/{id}/events/stream` 同一口径（落库序号）。

    注意：**增量文本不落库**，重连能拿到生命周期事件与最终消息，
    但拿不回断流前已经流出的那段文字。
    """
    started = time.perf_counter()
    path = f"/api/v1/ws/runs/{run_id}/events"
    if not settings.ws_enabled:
        await _reject(websocket, WS_CLOSE_POLICY, _REASON_DISABLED)
        _log_connection(path, "disabled", started)
        return
    if not origin_allowed(websocket.headers.get("origin")):
        await _reject(websocket, WS_CLOSE_POLICY, _REASON_BAD_ORIGIN)
        _log_connection(path, "bad_origin", started)
        return

    async with _ws_context():
        try:
            principal = await authenticate_ws(token, db)
        except AppError as exc:
            await _reject(websocket, close_code_for(exc), _REASON_UNAUTHORIZED)
            _log_connection(path, "unauthorized", started)
            return
        try:
            require_ws_permission(principal, READ)
        except AppError as exc:
            await _reject(websocket, close_code_for(exc), _REASON_FORBIDDEN)
            _log_connection(path, "forbidden", started)
            return

        # 跨租户的运行同样按「不存在」处理。
        run = db.get(Run, run_id)
        if run is None:
            await _reject(websocket, WS_CLOSE_NOT_FOUND, _REASON_NOT_FOUND)
            _log_connection(path, "not_found", started)
            return
        if run.conversation_id is not None:
            conversation = db.get(Conversation, run.conversation_id)
            try:
                if conversation is not None:
                    _require_conversation_read(db, principal, conversation)
                elif abac.conversation_read_filter(db, principal, Run.conversation_id):
                    await _reject(websocket, WS_CLOSE_NOT_FOUND, _REASON_NOT_FOUND)
                    _log_connection(path, "not_found", started)
                    return
            except AppError as exc:
                await _reject(websocket, close_code_for(exc), _REASON_FORBIDDEN)
                _log_connection(path, "forbidden", started)
                return

        await websocket.accept()
        writer = _FrameWriter(websocket, use_event_seq=True)
        status = "closed"
        replay = replay_run_events(run_id, after=after)
        try:
            async for event in replay:
                if not await writer.send(event):
                    break
        except WebSocketDisconnect:
            status = "disconnected"
        finally:
            await replay.aclose()
            with contextlib.suppress(Exception):
                await websocket.close(code=1000)
            _log_connection(path, status, started)


def _parse_client_frame(raw: str) -> dict[str, Any] | None:
    """解析客户端帧。返回 None 表示不是合法 JSON 对象。"""
    try:
        frame = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(frame, dict):
        return None
    return frame


def _first_message(exc: ValidationError) -> str:
    """取第一条校验错误作为提示。"""
    errors = exc.errors()
    if not errors:
        return "请求内容不合法"
    first = errors[0]
    location = ".".join(str(item) for item in first.get("loc", ()))
    message = str(first.get("msg", "请求内容不合法"))
    return f"{location}: {message}" if location else message

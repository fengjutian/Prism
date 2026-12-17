"""入站 OpenAI 兼容层（P4）。

对外只暴露 `POST /v1/chat/completions`：

- 鉴权复用平台 API Key（`Authorization: Bearer oak_...`），要求 `write:agents`；
- 模型选路/重试/熔断/配额全部走现有 `Gateway`，不另写一套；
- 支持非流式与 SSE 流式；`tools` 原样透传；
- 默认关闭（`GATEWAY_INBOUND_ENABLED=false`），开启后才会注册可用响应。

兼容范围是**文本与工具调用**：`temperature` / `max_tokens` 等采样参数接收但
不转发（当前 Gateway 的 `stream()` 不暴露采样参数），`n>1` 明确拒绝。
"""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.core.config import settings
from app.core.errors import AppError
from app.core.security import WRITE_AGENTS, Principal
from app.db.session import get_db
from app.services.governance.rate_limit import hit_limit
from app.services.model_providers.gateway import Gateway
from app.services.model_providers.model_gateway import ModelReply, StreamDone, TextDelta
from app.services.usage_reporting import tokenizer
from app.services.usage_reporting.quota import QuotaScope

router = APIRouter(tags=["openai-compatible"])


class ChatCompletionRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    model: str = Field(min_length=1, max_length=200)
    messages: list[dict[str, Any]] = Field(min_length=1)
    stream: bool = False
    tools: list[dict[str, Any]] | None = None
    n: int = 1


def build_chat_gateway(db: Session, principal: Principal) -> Gateway:
    """测试注入点：替换这一层就能用假上游跑完整 HTTP 契约。"""
    return Gateway(
        scope=QuotaScope(key_id=principal.key_id, user_id=principal.user_id, tenant_id=principal.tenant_id),
        db=db,
    )


def _error(exc: AppError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code or 500,
        content={
            "error": {
                "message": exc.message,
                "type": exc.code,
                "code": exc.code,
            }
        },
    )


def _usage(reply: ModelReply | None, messages: list[dict[str, Any]], text: str) -> dict[str, int]:
    if reply is not None and reply.prompt_tokens is not None:
        prompt = reply.prompt_tokens
    else:
        prompt = tokenizer.count_messages(messages)
    completion = (
        reply.completion_tokens if reply and reply.completion_tokens is not None else tokenizer.count_text(text)
    )
    return {
        "prompt_tokens": int(prompt),
        "completion_tokens": int(completion),
        "total_tokens": int(prompt) + int(completion),
    }


def _completion(
    *,
    model: str,
    text: str,
    reply: ModelReply | None,
    messages: list[dict[str, Any]],
) -> dict[str, Any]:
    tool_calls = []
    if reply is not None:
        tool_calls = [
            {
                "id": call.id,
                "type": "function",
                "function": {"name": call.name, "arguments": json.dumps(call.arguments, ensure_ascii=False)},
            }
            for call in reply.tool_calls
        ]
    message: dict[str, Any] = {"role": "assistant", "content": text or None}
    if tool_calls:
        message["tool_calls"] = tool_calls
    return {
        "id": f"chatcmpl-{uuid4().hex[:24]}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": message,
                "finish_reason": "tool_calls" if tool_calls else "stop",
            }
        ],
        "usage": _usage(reply, messages, text),
    }


async def _collect(gateway: Gateway, request: ChatCompletionRequest) -> tuple[str, ModelReply | None]:
    text = ""
    reply: ModelReply | None = None
    async for event in gateway.stream(model=request.model, messages=request.messages, tools=request.tools):
        if isinstance(event, TextDelta):
            text += event.text
        elif isinstance(event, StreamDone):
            reply = event.reply
            break
    return (reply.text if reply is not None and reply.text else text), reply


def _chunk(*, model: str, delta: dict[str, Any], finish_reason: str | None = None, usage=None) -> str:
    payload: dict[str, Any] = {
        "id": f"chatcmpl-{uuid4().hex[:24]}",
        "object": "chat.completion.chunk",
        "created": int(time.time()),
        "model": model,
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish_reason}],
    }
    if usage is not None:
        payload["usage"] = usage
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


async def _stream(gateway: Gateway, request: ChatCompletionRequest) -> AsyncIterator[str]:
    text = ""
    reply: ModelReply | None = None
    yield _chunk(model=request.model, delta={"role": "assistant"})
    try:
        async for event in gateway.stream(model=request.model, messages=request.messages, tools=request.tools):
            if isinstance(event, TextDelta):
                text += event.text
                yield _chunk(model=request.model, delta={"content": event.text})
            elif isinstance(event, StreamDone):
                reply = event.reply
                break
        final_text = reply.text if reply is not None and reply.text else text
        yield _chunk(
            model=request.model,
            delta={},
            finish_reason="stop",
            usage=_usage(reply, request.messages, final_text),
        )
    except AppError as exc:
        error = {"error": {"message": exc.message, "type": exc.code, "code": exc.code}}
        yield f"data: {json.dumps(error, ensure_ascii=False)}\n\n"
    yield "data: [DONE]\n\n"


@router.post("/v1/chat/completions", include_in_schema=False)
async def chat_completions(
    payload: ChatCompletionRequest,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    if not settings.gateway_inbound_enabled:
        return JSONResponse(status_code=404, content={"error": {"message": "Not Found", "type": "not_found"}})
    if payload.n != 1:
        return JSONResponse(
            status_code=400,
            content={"error": {"message": "只支持 n=1", "type": "invalid_request_error"}},
        )
    retry_after = await hit_limit(
        f"openai:{principal.key_id}",
        limit=settings.gateway_inbound_rate_limit_per_minute,
    )
    if retry_after is not None:
        return JSONResponse(
            status_code=429,
            headers={"Retry-After": str(int(retry_after) + 1)},
            content={"error": {"message": "请求过于频繁", "type": "rate_limit_error"}},
        )

    gateway = build_chat_gateway(db, principal)
    try:
        if payload.stream:
            return StreamingResponse(
                _stream(gateway, payload),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            )
        text, reply = await _collect(gateway, payload)
        return _completion(model=payload.model, text=text, reply=reply, messages=payload.messages)
    except AppError as exc:
        return _error(exc)

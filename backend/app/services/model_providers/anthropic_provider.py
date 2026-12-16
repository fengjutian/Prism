"""Anthropic Messages API 适配。

为什么值得单独写一个 provider：Anthropic 的 messages API 与 OpenAI 兼容层
**形状不同**，直接复用必错：

| | OpenAI 兼容 | Anthropic |
|---|---|---|
| system | `messages` 里的一条 | **顶层字段** `system` |
| content | 字符串或 parts | **block 数组** `[{type:"text",text:...}]` |
| 工具调用 | `tool_calls[].function` | **content 里的 `tool_use` block** |
| 工具结果 | `role:"tool"` 消息 | **user 消息里的 `tool_result` block** |
| 结束原因 | `finish_reason` | **`stop_reason`** |
| token | `prompt_tokens` / `completion_tokens` | **`input_tokens` / `output_tokens`** |
| 鉴权 | `Authorization: Bearer` | `x-api-key` + `anthropic-version` |

**不引入 `anthropic` SDK**：本仓 provider 层全是 httpx + `httpx.MockTransport`
打桩，SDK 不可 mock，测试就会依赖真装 Anthropic。

**token 口径**：`model_gateway.py` 的 `_usage_fields()` 只认
`prompt_tokens` / `completion_tokens`，Anthropic 的 `input_tokens` /
`output_tokens` 会落进「reserved」（当成模型没上报）。所以这里**自己映射**，
不让上报的 token 被当成估的。
"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from typing import Any

import httpx

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.services.governance.data_egress import check_destination
from app.services.model_providers.model_connection import (
    AUTH_STYLE_X_API_KEY,
    ModelConnection,
    require_vision_model,
)
from app.services.model_providers.model_gateway import (
    ModelProvider,
    ModelReply,
    ReasoningDelta,
    StreamDone,
    TextDelta,
    ToolCall,
)

logger = logging.getLogger(__name__)

# Anthropic 的消息端点（相对 base_url）。
MESSAGES_PATH = "v1/messages"

# Anthropic **必须**给 max_tokens（不像 OpenAI 可以不发）。
DEFAULT_MAX_TOKENS = 4096

# 开了扩展思考时，max_tokens 必须大于 budget_tokens。
BUDGET_HEADROOM = 1024


def _image_block(url: str) -> dict[str, Any]:
    """把平台里的图片地址变成 Anthropic 的 image block。

    - `data:` URI → base64 source（Anthropic 直接认）；
    - http(s) 地址 → url source（由上游去取，平台不下载图片）；
    - 其它 → 422（没有别的办法在不下载图片的前提下把它交给上游）。
    """
    if url.startswith("data:"):
        header, _, data = url.partition(",")
        media_type = header[5:].split(";")[0] or "image/png"
        if not data:
            raise AppError(ErrorCode.VALIDATION_ERROR, "图片 data URI 没有数据", status_code=422)
        return {
            "type": "image",
            "source": {"type": "base64", "media_type": media_type, "data": data},
        }
    if url.startswith("http://") or url.startswith("https://"):
        return {"type": "image", "source": {"type": "url", "url": url}}
    raise AppError(
        ErrorCode.VALIDATION_ERROR,
        "Anthropic 只接受 data: 图片或 http(s) 图片地址",
        status_code=422,
    )


def _tool_block(tool: dict[str, Any]) -> dict[str, Any]:
    """OpenAI 形状的工具定义 → Anthropic 的 `input_schema`。

    平台里的工具定义是 OpenAI 形状（`{"type":"function","function":{...}}`），
    Anthropic 要的是顶层 `name` + `input_schema`。
    """
    raw_function = tool.get("function")
    function = raw_function if isinstance(raw_function, dict) else tool
    name = str(function.get("name") or "")
    if not name:
        raise AppError(ErrorCode.VALIDATION_ERROR, "工具定义缺少名称", status_code=422)
    block: dict[str, Any] = {"name": name}
    description = function.get("description")
    if description:
        block["description"] = str(description)
    schema = function.get("parameters") or function.get("input_schema") or {}
    block["input_schema"] = schema if isinstance(schema, dict) else {"type": "object"}
    tool_type = tool.get("type")
    if tool_type and tool_type != "function":
        block["type"] = tool_type
    return block


def _tool_use_block(call: dict[str, Any]) -> dict[str, Any]:
    """历史里的 OpenAI 形状工具调用 → Anthropic 的 `tool_use` block。"""
    function = call.get("function")
    function = function if isinstance(function, dict) else {}
    name = str(function.get("name") or "")
    raw_arguments = function.get("arguments") or "{}"
    try:
        arguments = json.loads(raw_arguments) if isinstance(raw_arguments, str) else raw_arguments
    except json.JSONDecodeError:
        arguments = {}
    if not isinstance(arguments, dict):
        arguments = {}
    return {
        "type": "tool_use",
        "id": str(call.get("id") or ""),
        "name": name,
        "input": arguments,
    }


def _tool_result_block(message: dict[str, Any]) -> dict[str, Any]:
    """历史里的工具结果消息 → Anthropic 的 `tool_result` block。

    Anthropic 要求工具结果放在 **user** 消息里，且必须带 `tool_use_id`。
    """
    content = message.get("content")
    text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
    return {
        "type": "tool_result",
        "tool_use_id": str(message.get("tool_call_id") or ""),
        "content": text,
    }


class AnthropicProvider(ModelProvider):
    """Anthropic messages API 的 provider。"""

    def __init__(
        self,
        transport: httpx.AsyncBaseTransport | None = None,
        connection: ModelConnection | None = None,
        *,
        base_url: str = "",
        api_key: str = "",
        timeout: float | None = None,
        validate_vision: bool = True,
    ) -> None:
        # transport 可注入，便于测试中拦截 HTTP 而不真正联网。
        self._transport = transport
        # connection 由网关按上游传入；不传则用这里给的 base_url/key。
        self._connection = connection
        self._base_url = base_url
        self._api_key = api_key
        self._timeout = timeout
        # 网关已经按**该上游**判断过视觉能力时置 False（能力标记可以按上游/模型配）。
        self._validate_vision = validate_vision

    # ------------------------------------------------------------------
    # 请求
    # ------------------------------------------------------------------

    def _resolve_connection(self) -> ModelConnection:
        if self._connection is not None:
            return self._connection
        base_url = (self._base_url or "").rstrip("/")
        if not base_url:
            raise AppError(
                ErrorCode.MODEL_NOT_CONFIGURED,
                "Anthropic 未配置：请设置上游 base_url",
                status_code=424,
            )
        timeout = self._timeout if self._timeout is not None else settings.model_timeout_seconds
        return ModelConnection(base_url, self._api_key, timeout, auth_style=AUTH_STYLE_X_API_KEY)

    def _build_payload(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
    ) -> dict[str, Any]:
        """把平台的 OpenAI 形状消息翻成 Anthropic 形状。"""
        system_parts: list[str] = []
        request_messages: list[dict[str, Any]] = []
        pending_tool_results: list[dict[str, Any]] = []

        def flush_tool_results() -> None:
            """连续的工具结果合并成**一条** user 消息。

            Anthropic 要求 tool_result 出现在 user 消息里，而且这些块必须是
            该消息的首批内容。
            """
            if not pending_tool_results:
                return
            request_messages.append({"role": "user", "content": list(pending_tool_results)})
            pending_tool_results.clear()

        for message in messages:
            role = str(message.get("role") or "user")
            text = message.get("content")

            if role == "system":
                # system 是**顶层字段**，不是消息。
                if isinstance(text, str) and text:
                    system_parts.append(text)
                continue

            if role == "tool":
                pending_tool_results.append(_tool_result_block(message))
                continue

            flush_tool_results()

            blocks: list[dict[str, Any]] = []
            if role == "assistant":
                if isinstance(text, str) and text:
                    blocks.append({"type": "text", "text": text})
                for call in message.get("tool_calls") or []:
                    blocks.append(_tool_use_block(call))
            else:
                if isinstance(text, str) and text:
                    blocks.append({"type": "text", "text": text})
                for url in message.get("image_urls") or []:
                    blocks.append(_image_block(str(url)))

            if not blocks:
                # 空消息 Anthropic 会拒（content 至少要有一个块）。
                continue
            request_messages.append({"role": role, "content": blocks})

        flush_tool_results()

        payload: dict[str, Any] = {
            "model": model,
            "max_tokens": self._max_tokens(model),
            "messages": request_messages,
            "stream": True,
        }
        if system_parts:
            payload["system"] = "\n\n".join(system_parts)
        if tools:
            payload["tools"] = [_tool_block(tool) for tool in tools]
        return payload

    def _max_tokens(self, model: str) -> int:
        """max_tokens。

        开了扩展思考时它必须**大于** budget_tokens，否则上游直接拒。
        """
        capabilities = settings.model_capabilities.get(model)
        if capabilities is None:
            return DEFAULT_MAX_TOKENS
        budget = capabilities.reasoning_fields().get("thinking")
        if isinstance(budget, dict):
            tokens = budget.get("budget_tokens")
            if isinstance(tokens, int) and not isinstance(tokens, bool):
                return max(DEFAULT_MAX_TOKENS, tokens + BUDGET_HEADROOM)
        return DEFAULT_MAX_TOKENS

    # ------------------------------------------------------------------
    # 流
    # ------------------------------------------------------------------

    async def stream(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> AsyncIterator[TextDelta | ReasoningDelta | StreamDone]:
        payload = self._build_payload(model=model, messages=messages, tools=tools)

        capabilities = settings.model_capabilities.get(model)
        if capabilities is not None:
            if not capabilities.chat_eligible:
                raise AppError(
                    ErrorCode.VALIDATION_ERROR,
                    f"模型 {model} 未配置为聊天模型",
                    status_code=422,
                )
            reasoning = capabilities.reasoning_fields()
            if reasoning:
                payload.update(reasoning)

        if any(message.get("image_urls") for message in messages) and self._validate_vision:
            require_vision_model(model)

        connection = self._resolve_connection()
        destination = connection.url(MESSAGES_PATH)
        check_destination("model", destination)
        timeout = httpx.Timeout(connection.timeout, connect=10.0)
        async with httpx.AsyncClient(transport=self._transport, timeout=timeout) as client:
            try:
                async with client.stream(
                    "POST",
                    destination,
                    headers=connection.headers,
                    json=payload,
                ) as response:
                    if response.status_code >= 400:
                        await response.aread()
                        raise self._http_error(response)
                    content_type = response.headers.get("content-type", "")
                    if "text/event-stream" not in content_type:
                        # 有些网关忽略 stream=true，直接返回整包 JSON：兼容处理。
                        body = await response.aread()
                        yield StreamDone(reply=self._parse_whole_body(body))
                        return
                    async for event in self._consume_sse(response):
                        yield event
            except httpx.TimeoutException as exc:
                logger.warning("anthropic provider timeout", extra={"fields": {"model": model}})
                raise AppError(
                    ErrorCode.MODEL_PROVIDER_ERROR,
                    "模型服务响应超时，请稍后重试",
                    status_code=504,
                ) from exc
            except httpx.HTTPError as exc:
                logger.warning(
                    "anthropic provider transport error",
                    extra={"fields": {"model": model, "error": type(exc).__name__}},
                )
                raise AppError(
                    ErrorCode.MODEL_PROVIDER_ERROR,
                    "模型服务不可用，请稍后重试",
                    status_code=502,
                ) from exc

    @staticmethod
    def _http_error(response: httpx.Response) -> AppError:
        """上游状态码 → AppError。

        `provider_status` 原样透出：网关要靠它区分「该重试」（429/5xx）
        与「重试也没用」（400/401/403/404/422）。
        """
        logger.warning(
            "anthropic provider bad status",
            extra={"fields": {"provider_status": response.status_code}},
        )
        details: dict[str, Any] = {"provider_status": response.status_code}
        try:
            payload = response.json()
        except ValueError:
            payload = None
        if isinstance(payload, dict):
            error = payload.get("error")
            if isinstance(error, dict):
                error_type = error.get("type")
                message = error.get("message")
                if isinstance(error_type, str):
                    details["provider_error_type"] = error_type
                if isinstance(message, str) and message:
                    details["provider_error"] = message[:300]
        return AppError(
            ErrorCode.MODEL_PROVIDER_ERROR,
            f"Anthropic 返回错误状态 {response.status_code}",
            status_code=502,
            details=details,
        )

    async def _consume_sse(
        self, response: httpx.Response
    ) -> AsyncIterator[TextDelta | ReasoningDelta | StreamDone]:
        """解析 Anthropic 的 SSE 事件流。

        事件类型：message_start / content_block_start / content_block_delta /
        content_block_stop / message_delta / message_stop / ping / error。
        """
        text_parts: list[str] = []
        # index → block 状态（tool_use 的 id/name/入参都挂在 block 上）
        blocks: dict[int, dict[str, Any]] = {}
        input_tokens: int | None = None
        output_tokens: int | None = None
        stop_reason: str | None = None

        async for line in response.aiter_lines():
            if not line or not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if not data or data == "[DONE]":
                continue
            try:
                event = json.loads(data)
            except json.JSONDecodeError:
                logger.warning("anthropic provider sent malformed SSE chunk")
                continue
            if not isinstance(event, dict):
                continue

            event_type = str(event.get("type") or "")

            if event_type == "error":
                error = event.get("error") or {}
                details: dict[str, Any] = {}
                if isinstance(error, dict):
                    error_type = error.get("type")
                    message = error.get("message")
                    if isinstance(error_type, str):
                        details["provider_error_type"] = error_type
                    if isinstance(message, str) and message:
                        details["provider_error"] = message[:300]
                raise AppError(
                    ErrorCode.MODEL_PROVIDER_ERROR,
                    "Anthropic 返回错误事件",
                    status_code=502,
                    details=details,
                )

            if event_type == "message_start":
                message = event.get("message") or {}
                usage = message.get("usage") if isinstance(message, dict) else None
                input_tokens = _int_or_none(usage.get("input_tokens") if isinstance(usage, dict) else None)
                output_tokens = _int_or_none(usage.get("output_tokens") if isinstance(usage, dict) else None)
                continue

            if event_type == "content_block_start":
                index = int(event.get("index") or 0)
                block = event.get("content_block") or {}
                blocks[index] = {
                    "type": str(block.get("type") or ""),
                    "id": str(block.get("id") or ""),
                    "name": str(block.get("name") or ""),
                    "input": block.get("input") if isinstance(block.get("input"), dict) else {},
                    "json": "",
                }
                continue

            if event_type == "content_block_delta":
                index = int(event.get("index") or 0)
                delta = event.get("delta") or {}
                delta_type = str(delta.get("type") or "")
                if delta_type == "text_delta":
                    text = delta.get("text")
                    if isinstance(text, str) and text:
                        text_parts.append(text)
                        yield TextDelta(text=text)
                elif delta_type == "thinking_delta":
                    thinking = delta.get("thinking")
                    if isinstance(thinking, str) and thinking:
                        yield ReasoningDelta(text=thinking)
                elif delta_type == "input_json_delta":
                    partial = delta.get("partial_json")
                    slot = blocks.setdefault(
                        index,
                        {"type": "tool_use", "id": "", "name": "", "input": {}, "json": ""},
                    )
                    if isinstance(partial, str):
                        slot["json"] += partial
                continue

            if event_type == "message_delta":
                delta = event.get("delta") or {}
                reason = delta.get("stop_reason")
                if isinstance(reason, str):
                    # Anthropic 用 stop_reason 取代 finish_reason。
                    stop_reason = reason
                usage = event.get("usage")
                if isinstance(usage, dict):
                    reported = _int_or_none(usage.get("output_tokens"))
                    if reported is not None:
                        output_tokens = reported
                continue

        tool_calls: list[ToolCall] = []
        for index in sorted(blocks):
            block = blocks[index]
            if block["type"] != "tool_use":
                continue
            arguments = block["input"]
            raw_json = block.get("json") or ""
            if raw_json:
                try:
                    parsed = json.loads(raw_json)
                except json.JSONDecodeError:
                    logger.warning("anthropic tool_use input is not valid JSON")
                    parsed = None
                if isinstance(parsed, dict):
                    arguments = parsed
            tool_calls.append(
                ToolCall(
                    id=block["id"] or f"call_{index}",
                    name=block["name"],
                    arguments=arguments if isinstance(arguments, dict) else {},
                )
            )

        text = "".join(text_parts)
        if not text and not tool_calls:
            raise AppError(
                ErrorCode.MODEL_PROVIDER_ERROR,
                "模型返回了空回复",
                status_code=502,
            )
        logger.debug(
            "anthropic reply finished",
            extra={"fields": {"model": "anthropic", "stop_reason": stop_reason or ""}},
        )
        yield StreamDone(
            reply=ModelReply(
                text=text,
                tool_calls=tuple(tool_calls),
                # Anthropic 的 usage 字段名与 OpenAI 不同，必须自己映射：
                # 映射错了会被网关当成「模型没上报」而按预留额记账。
                prompt_tokens=input_tokens,
                completion_tokens=output_tokens,
            )
        )

    @staticmethod
    def _parse_whole_body(body: bytes) -> ModelReply:
        """解析非流式（整包 JSON）响应。"""
        try:
            payload = json.loads(body)
        except ValueError as exc:
            logger.warning("anthropic provider malformed response")
            raise AppError(
                ErrorCode.MODEL_PROVIDER_ERROR,
                "模型服务返回了无法解析的响应",
                status_code=502,
            ) from exc
        if not isinstance(payload, dict):
            raise AppError(
                ErrorCode.MODEL_PROVIDER_ERROR,
                "模型服务返回了无法解析的响应",
                status_code=502,
            )

        text_parts: list[str] = []
        tool_calls: list[ToolCall] = []
        for index, block in enumerate(payload.get("content") or []):
            if not isinstance(block, dict):
                continue
            block_type = block.get("type")
            if block_type == "text":
                text = block.get("text")
                if isinstance(text, str):
                    text_parts.append(text)
            elif block_type == "tool_use":
                arguments = block.get("input")
                tool_calls.append(
                    ToolCall(
                        id=str(block.get("id") or f"call_{index}"),
                        name=str(block.get("name") or ""),
                        arguments=arguments if isinstance(arguments, dict) else {},
                    )
                )

        usage = payload.get("usage")
        prompt_tokens = _int_or_none(usage.get("input_tokens") if isinstance(usage, dict) else None)
        completion_tokens = _int_or_none(usage.get("output_tokens") if isinstance(usage, dict) else None)
        text = "".join(text_parts)
        if not text and not tool_calls:
            raise AppError(
                ErrorCode.MODEL_PROVIDER_ERROR,
                "模型返回了空回复",
                status_code=502,
            )
        return ModelReply(
            text=text,
            tool_calls=tuple(tool_calls),
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
        )


def _int_or_none(value: Any) -> int | None:
    """只认整数（bool 不算整数）。"""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value

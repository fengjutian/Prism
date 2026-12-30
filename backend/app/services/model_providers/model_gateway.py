"""模型网关。

Provider 只负责「输入消息 → 输出回复」，其中回复可能包含工具调用请求。
注意：模型**只能提出**工具调用请求，是否执行由 app.services.tooling.core.gateway 决定。

流式设计：`stream()` 是唯一实现入口，`generate()` 只是把它收集成完整回复。
这样非流式与流式共享同一套解析逻辑，不会出现两套行为不一致。
"""

import json
import logging
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from functools import partial
from importlib import import_module
from typing import Any, TypedDict

import httpx

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.model_capabilities import ModelCapabilities
from app.services.governance.data_egress import check_destination
from app.services.model_providers.model_connection import (
    ModelConnection,
    openai_connection,
    require_vision_model,
)
from app.services.model_providers.protocol_adapter import OPENAI_COMPATIBLE_ADAPTER, ModelProtocolAdapter
from app.services.model_providers.provider_errors import RetryWait, check_response_error, provider_error

_load_ollama_provider = partial(import_module, "app.services.model_providers.ollama_provider")

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ToolCall:
    """模型提出的一个工具调用请求。"""

    id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class ModelReply:
    text: str = ""
    tool_calls: tuple[ToolCall, ...] = field(default_factory=tuple)
    # 模型上报的 token 数。
    # None 表示「模型没有上报」——和「上报为 0」是两回事，不能混：
    # 报表里前者是缺数据，后者是真的没消耗。用字符数冒充 token 数更不行。
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    # 下面两个由**网关**填写（provider 本身不填）：
    # 实际服务这次请求的上游 id，以及 token 的来源（reported=模型上报 /
    # reserved=模型没上报、按预留额记账）。分开的理由是「谁服务了这次请求」
    # 与「token 是怎么来的」是两个问题：换上游不该污染报表，而没上报的
    # token 必须能被看出来是估的。
    provider_id: str = ""
    usage_source: str = ""
    finish_reason: str = ""


@dataclass(frozen=True)
class TextDelta:
    """增量文本。"""

    text: str


@dataclass(frozen=True)
class ReasoningDelta:
    """增量思考文本（模型的内部推理，不属于最终正文）。

    思考内容只用于实时展示，不进入最终回复，也不落库。各上游的字段名不同
    （`reasoning_content` / `reasoning` / `thinking`），由 provider 统一成这个事件。
    """

    text: str


@dataclass(frozen=True)
class StreamDone:
    """流结束，携带完整回复。"""

    reply: ModelReply


StreamEvent = TextDelta | ReasoningDelta | StreamDone


def _delta_reasoning_text(delta: dict[str, Any]) -> str:
    """从 OpenAI 兼容的 delta 里取思考文本。

    DeepSeek / Qwen 用 `reasoning_content`，OpenRouter 用 `reasoning`，
    也有上游用 `thinking`。只认字符串，避免把结构化的 `reasoning_details` 当正文。
    """
    for key in ("reasoning_content", "reasoning", "thinking"):
        value = delta.get(key)
        if isinstance(value, str) and value:
            return value
    details = delta.get("reasoning_details")
    if isinstance(details, list):
        parts: list[str] = []
        for item in details:
            if not isinstance(item, dict):
                continue
            text = item.get("text") or item.get("summary")
            if isinstance(text, str):
                parts.append(text)
        return "".join(parts)
    return ""


class _UsageFieldRejected(Exception):
    """服务端不认 `stream_options` 而返回 400：去掉它重试一次即可。

    只在**还没产出任何事件**时抛出——那时重试不会造成重复内容。
    """


def _retry_after_seconds(response: httpx.Response) -> int | None:
    """读上游的 Retry-After（只认秒数形式）。

    429 时上游会给出建议等待时间；网关用它决定退避多久，但会**封顶**
    （默认 5 秒），否则一个「等 3600 秒」的 Retry-After 会把请求挂死。
    认不出（HTTP-date 形式）就返回 None，由网关用默认退避。
    """
    raw = response.headers.get("retry-after")
    if not raw:
        return None
    try:
        value = int(raw.strip())
    except (TypeError, ValueError):
        return None
    return value if value >= 0 else None


# 各家对「输入超上下文窗口」的措辞不一样，这里只认最稳定的几个片段。
# 命中就标 details["context_overflow"]，让摘要能降级重试；**不影响**错误码本身。
_CONTEXT_OVERFLOW_MARKERS = (
    "context_length_exceeded",
    "maximum context length",
    "context window",
    "too many tokens",
    "prompt is too long",
    "input is too long",
)


def _looks_like_context_overflow(body: bytes) -> bool:
    try:
        text = body.decode("utf-8", errors="replace")[:4000].lower()
    except Exception:  # noqa: BLE001 - 分类失败就当普通错误
        return False
    return any(marker in text for marker in _CONTEXT_OVERFLOW_MARKERS)


class UsageFields(TypedDict):
    """`ModelReply` 的 token 统计字段。

    用 TypedDict 而不是 `dict[str, int | None]`：这些字段是拿 `**` 展开进
    `ModelReply(...)` 的，字典的键名就是构造参数名。写成普通 dict 的话，
    键名打错 mypy 也看不见（`**dict[str, X]` 不校验键）。
    """

    prompt_tokens: int | None
    completion_tokens: int | None


def _usage_fields(usage: dict[str, Any] | None) -> UsageFields:
    """把 provider 上报的 usage 规整成 ModelReply 的两个字段。

    没有上报就返回 None（缺数据），**不**拿字符数去猜 token 数——
    猜出来的数字混进汇总里，会让人以为那是真实计量。
    """
    if not usage:
        return {"prompt_tokens": None, "completion_tokens": None}

    def _pick(key: str) -> int | None:
        value = usage.get(key)
        if isinstance(value, bool) or not isinstance(value, int | float):
            return None
        return int(value)

    return {
        "prompt_tokens": _pick("prompt_tokens"),
        "completion_tokens": _pick("completion_tokens"),
    }


def _tool_calls_from_raw(
    raw_calls: list[dict[str, Any]], upstream_to_canonical: dict[str, str] | None = None
) -> tuple[ToolCall, ...]:
    tool_calls: list[ToolCall] = []
    for index, raw in enumerate(raw_calls):
        function = raw.get("function") or {}
        name = function.get("name") or ""
        if upstream_to_canonical:
            name = upstream_to_canonical.get(name, name)
        raw_arguments = function.get("arguments", "{}")
        try:
            arguments = json.loads(raw_arguments) if isinstance(raw_arguments, str) else raw_arguments
        except json.JSONDecodeError as exc:
            raise AppError(
                ErrorCode.MODEL_PROVIDER_ERROR,
                "模型返回的工具参数不是合法 JSON",
                status_code=502,
                details={"invalid_tool_arguments": True},
            ) from exc
        if not isinstance(arguments, dict) or not name:
            raise AppError(
                ErrorCode.MODEL_PROVIDER_ERROR,
                "模型返回了无法解析的工具调用",
                status_code=502,
                details={"invalid_tool_arguments": True},
            )
        tool_calls.append(ToolCall(id=raw.get("id") or f"call_{index}", name=name, arguments=arguments))
    return tuple(tool_calls)


class ModelProvider(ABC):
    @abstractmethod
    def stream(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> AsyncIterator[StreamEvent | RetryWait]:
        """产出增量文本，最后产出一个 StreamDone。

        返回类型里带 `RetryWait`：**网关**（Gateway）在上游限流/繁忙时会先吐一条
        「等一会儿再试」的提示再重试，调用方据此决定是把提示透传给用户还是自己等。
        裸 provider 自己不会产生它——联合类型只是把这条约定写进契约，
        让 Gateway 这个子类在 LSP 上真的是基类的子类型。
        """
        raise NotImplementedError

    async def generate(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> ModelReply:
        """把流式结果收集成完整回复（非流式调用方使用）。"""
        reply = ModelReply()
        async for event in self.stream(model=model, messages=messages, tools=tools):
            if isinstance(event, StreamDone):
                reply = event.reply
        return reply


def _tool_directive(messages: list[dict[str, Any]]) -> tuple[str, dict[str, Any]] | None:
    """解析 Mock 的显式工具调用指令：`CALL:<name> {json}`。"""
    if not messages:
        return None
    last = messages[-1]
    if last.get("role") != "user":
        return None

    text = str(last.get("content") or "").strip()
    if not text.upper().startswith("CALL:"):
        return None

    rest = text[5:].strip()
    name, _, raw = rest.partition(" ")
    name = name.strip()
    if not name:
        return None

    try:
        # 只取指令里的第一个 JSON 值：平台可能在用户消息后面追加「复核参考资料」
        # 等附加材料（continuation.plan_for_run），那不是指令的一部分。
        arguments = json.JSONDecoder().raw_decode(raw)[0] if raw.strip() else {}
    except json.JSONDecodeError:
        return None
    if not isinstance(arguments, dict):
        return None
    return name, arguments


class MockProvider(ModelProvider):
    """确定性 Mock：默认只产出文本。

    为了让本地演示与 e2e 能走通「模型发起工具调用」的路径，
    支持一条显式指令：当**最后一条消息是用户消息**且以 `CALL:` 开头时，
    例如 `CALL:echo {"text":"hi"}`，就产出一个对应的工具调用而不是文本。
    收到工具结果后（最后一条不是用户消息）恢复成普通文本回复。
    """

    CHUNK_SIZE = 8

    def _render(self, model: str, messages: list[dict[str, Any]]) -> str:
        user_text = next(
            (m.get("content") or "" for m in reversed(messages) if m.get("role") == "user"),
            "",
        )
        return (
            f"这是 Mock Agent 回复（模型：{model}）。\n\n"
            f"我收到了你的问题：{user_text}\n\n"
            "当前已打通 Agent、会话、消息和模型适配器的基础闭环。"
        )

    async def stream(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> AsyncIterator[StreamEvent]:
        directive = _tool_directive(messages)
        if directive is not None:
            name, arguments = directive
            yield StreamDone(
                reply=ModelReply(
                    text="",
                    tool_calls=(ToolCall(id="call_1", name=name, arguments=arguments),),
                )
            )
            return

        text = self._render(model, messages)
        for start in range(0, len(text), self.CHUNK_SIZE):
            yield TextDelta(text=text[start : start + self.CHUNK_SIZE])
        yield StreamDone(reply=ModelReply(text=text))


_MINIMAX_TOOL_MARKER = "]<]minimax[>[<tool_call>"


def _check_tool_markup(text: str) -> None:
    if _MINIMAX_TOOL_MARKER in text:
        raise AppError(
            ErrorCode.MODEL_PROVIDER_ERROR,
            "模型将工具调用写入了正文，该调用未执行。请重新请求。",
            status_code=502,
            details={"invalid_tool_markup": True},
        )


class OpenAICompatibleProvider(ModelProvider):
    def __init__(
        self,
        transport: httpx.AsyncBaseTransport | None = None,
        connection: ModelConnection | None = None,
        validate_vision: bool = True,
        protocol_adapter: ModelProtocolAdapter | None = None,
        capability_for: Callable[[str], ModelCapabilities | None] | None = None,
    ) -> None:
        # transport 可注入，便于测试中拦截 HTTP 而不真正联网。
        self._transport = transport
        # connection 由网关按上游传入；不传则沿用全局配置（今天的唯一用法）。
        self._connection = connection
        # 网关已经按**该上游**判断过视觉能力时置 False：
        # 能力标记允许按 "上游/模型" 配置，provider 内部再按全局配置查一遍会误杀。
        self._validate_vision = validate_vision
        self._protocol_adapter = protocol_adapter or OPENAI_COMPATIBLE_ADAPTER
        # 网关按候选注入，让目录库里按上游配置的能力也参与请求体构造。
        self._capability_for = capability_for

    async def stream(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> AsyncIterator[StreamEvent]:
        adapted = self._protocol_adapter.adapt(messages=messages, tools=tools)
        request_messages = []
        for message in adapted.messages:
            urls = message.get("image_urls")
            if not urls:
                request_messages.append(message)
                continue
            if self._validate_vision:
                require_vision_model(model)
            text = message.get("content")
            parts = [{"type": "text", "text": text}] if text else []
            parts.extend({"type": "image_url", "image_url": {"url": url}} for url in urls)
            request_messages.append({"role": "user", "content": parts})

        payload: dict[str, Any] = {
            "model": model,
            "messages": request_messages,
            "temperature": 0.2,
            "stream": True,
        }
        capabilities = (
            self._capability_for(model)
            if self._capability_for is not None
            else settings.model_capabilities.get(model)
        )
        if capabilities is not None:
            if not capabilities.chat_eligible:
                raise AppError(
                    ErrorCode.VALIDATION_ERROR,
                    f"模型 {model} 未配置为聊天模型",
                    status_code=422,
                )
            reasoning = capabilities.reasoning_fields()
            if reasoning and capabilities.adapter == "openai_reasoning_effort":
                payload.pop("temperature")
            payload.update(reasoning)
        if adapted.tools:
            payload["tools"] = adapted.tools
            payload["tool_choice"] = "auto"

        # OpenAI 兼容的流式接口默认**不**返回 usage，必须显式要：
        #   "stream_options": {"include_usage": true}
        # 但不是所有兼容服务都认这个字段，认不了的会直接 400。
        # 所以先带上试；万一因此被拒，去掉它再试一次（少一次往返，比报错强）。
        include_usage = settings.model_stream_include_usage
        retried_markup = False
        while True:
            request_payload = dict(payload)
            if include_usage:
                request_payload["stream_options"] = {"include_usage": True}
            try:
                async for event in self._stream_once(
                    model=model,
                    payload=request_payload,
                    upstream_to_canonical=adapted.upstream_to_canonical,
                ):
                    yield event
                return
            except AppError as exc:
                if (
                    not adapted.tools
                    or retried_markup
                    or exc.details not in ({"invalid_tool_markup": True}, {"invalid_tool_arguments": True})
                ):
                    raise
                retried_markup = True
                payload["messages"] = [
                    *request_messages,
                    {
                        "role": "user",
                        "content": "Retry the pending step using native tool_calls only. "
                        "Use only supplied tools with a complete JSON object for arguments. "
                        "Never put tool markup in content.",
                    },
                ]
            except _UsageFieldRejected:
                # 只在第一次（带了 stream_options）才退回；此时还没产出任何事件。
                if include_usage:
                    include_usage = False
                    logger.warning(
                        "model provider returned 400 with stream_options; retrying without it",
                        extra={"fields": {"model": model}},
                    )
                    continue
                raise

    async def _stream_once(
        self,
        *,
        model: str,
        payload: dict[str, Any],
        upstream_to_canonical: dict[str, str],
    ) -> AsyncIterator[StreamEvent]:
        connection = self._connection or openai_connection()
        destination = connection.url("chat/completions")
        check_destination("model", destination)
        try:
            async with (
                httpx.AsyncClient(
                    timeout=connection.timeout,
                    transport=self._transport,
                ) as client,
                client.stream(
                    "POST",
                    destination,
                    headers=connection.headers,
                    json=payload,
                ) as response,
            ):
                if response.status_code >= 400:
                    await response.aread()
                    if response.status_code == 400 and "stream_options" in payload:
                        raise _UsageFieldRejected()
                    logger.warning(
                        "model provider bad status",
                        extra={"fields": {"model": model, "provider_status": response.status_code}},
                    )
                    # provider_status 原样透出：网关要靠它区分「该重试」
                    # （429/5xx）与「重试也没用」（400/401/403/404/422）。
                    # 在这里压成 502 的话，网关只能把所有 4xx 都当可重试。
                    details: dict[str, Any] = {"provider_status": response.status_code}
                    retry_after = _retry_after_seconds(response)
                    if retry_after is not None:
                        details["retry_after"] = retry_after
                    if _looks_like_context_overflow(response.content):
                        # 单独标出来：摘要降级要靠它区分「输入太长」与「限流」。
                        # 不新增 ErrorCode——客户端按 code 分支的契约不因这件事改变。
                        details["context_overflow"] = True
                    raise provider_error(response.content, f"模型服务返回错误状态 {response.status_code}", details)

                content_type = response.headers.get("content-type", "")
                if "text/event-stream" not in content_type:
                    # 有些网关会忽略 stream=true，直接返回整包 JSON：兼容处理。
                    body = await response.aread()
                    yield StreamDone(
                        reply=self._parse_whole_body(body, upstream_to_canonical=upstream_to_canonical)
                    )
                    return

                async for event in self._consume_sse(response, upstream_to_canonical=upstream_to_canonical):
                    yield event
        except httpx.TimeoutException as exc:
            logger.warning("model provider timeout", extra={"fields": {"model": model}})
            raise AppError(
                ErrorCode.MODEL_PROVIDER_ERROR,
                "模型服务响应超时，请稍后重试",
                status_code=504,
            ) from exc
        except httpx.HTTPError as exc:
            logger.warning(
                "model provider transport error",
                extra={"fields": {"model": model, "error": type(exc).__name__}},
            )
            raise AppError(
                ErrorCode.MODEL_PROVIDER_ERROR,
                "模型服务不可用，请稍后重试",
                status_code=502,
            ) from exc

    async def _consume_sse(
        self, response: httpx.Response, *, upstream_to_canonical: dict[str, str]
    ) -> AsyncIterator[StreamEvent]:
        text_parts: list[str] = []
        pending = ""
        calls: dict[int, dict[str, str]] = {}
        finish_reason = ""
        usage: dict[str, Any] | None = None

        async for line in response.aiter_lines():
            if not line or not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if not data:
                continue
            if data == "[DONE]":
                break
            try:
                chunk = json.loads(data)
            except json.JSONDecodeError:
                logger.warning("model provider sent malformed SSE chunk")
                continue

            check_response_error(chunk)
            # usage 在**最后一个** chunk 里，而那个 chunk 的 choices 是空数组。
            # 必须在下面 `if not choices: continue` 之前读——放在后面就正好被丢掉。
            raw_usage = chunk.get("usage")
            if isinstance(raw_usage, dict) and raw_usage:
                usage = raw_usage

            choices = chunk.get("choices") or []
            if not choices:
                continue
            finish_reason = choices[0].get("finish_reason") or finish_reason
            delta = choices[0].get("delta") or {}

            reasoning = _delta_reasoning_text(delta)
            if reasoning:
                yield ReasoningDelta(text=reasoning)

            content = delta.get("content")
            if content:
                content = pending + content
                _check_tool_markup(content)
                # Hold a possible marker prefix across SSE chunk boundaries.
                pending = ""
                for size in range(min(len(content), len(_MINIMAX_TOOL_MARKER) - 1), 0, -1):
                    if content.endswith(_MINIMAX_TOOL_MARKER[:size]):
                        pending = content[-size:]
                        content = content[:-size]
                        break
                if content:
                    text_parts.append(content)
                    yield TextDelta(text=content)

            for item in delta.get("tool_calls") or []:
                index = int(item.get("index", 0))
                slot = calls.setdefault(index, {"id": "", "name": "", "arguments": ""})
                if item.get("id"):
                    slot["id"] = item["id"]
                function = item.get("function") or {}
                # name 通常一次到齐，arguments 是分片累积。
                if function.get("name"):
                    slot["name"] = function["name"]
                if function.get("arguments"):
                    slot["arguments"] += function["arguments"]

        if pending:
            text_parts.append(pending)
            yield TextDelta(text=pending)
        text = "".join(text_parts)
        tool_calls: tuple[ToolCall, ...] = ()
        if calls:
            raw_calls = [
                {
                    "id": calls[index]["id"],
                    "function": {
                        "name": calls[index]["name"],
                        "arguments": calls[index]["arguments"] or "{}",
                    },
                }
                for index in sorted(calls)
            ]
            tool_calls = _tool_calls_from_raw(raw_calls, upstream_to_canonical)

        if not text and not tool_calls:
            raise AppError(
                ErrorCode.MODEL_PROVIDER_ERROR,
                "模型返回了空回复",
                status_code=502,
            )
        yield StreamDone(
            reply=ModelReply(text=text, tool_calls=tool_calls, finish_reason=finish_reason, **_usage_fields(usage))
        )

    @staticmethod
    def _parse_whole_body(body: bytes, *, upstream_to_canonical: dict[str, str] | None = None) -> ModelReply:
        try:
            payload = json.loads(body)
            check_response_error(payload)
            message = payload["choices"][0]["message"]
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            logger.warning("model provider malformed response")
            raise AppError(
                ErrorCode.MODEL_PROVIDER_ERROR,
                "模型服务返回了无法解析的响应",
                status_code=502,
            ) from exc

        text = message.get("content") or ""
        _check_tool_markup(text)
        tool_calls = _tool_calls_from_raw(message.get("tool_calls") or [], upstream_to_canonical)
        if not text and not tool_calls:
            raise AppError(
                ErrorCode.MODEL_PROVIDER_ERROR,
                "模型返回了空回复",
                status_code=502,
            )
        raw_usage = payload.get("usage")
        return ModelReply(
            finish_reason=payload["choices"][0].get("finish_reason") or "",
            text=text,
            tool_calls=tool_calls,
            **_usage_fields(raw_usage if isinstance(raw_usage, dict) else None),
        )


def get_model_provider() -> ModelProvider:
    """按全局配置返回 provider。

    **已降级为兼容垫片**（deprecated）：多上游之后「用哪个上游」由网关决定，
    这个函数只在两处还有意义——

    1. `MODEL_PROVIDERS` 为空时的等价单上游（此时它就是网关的默认上游）；
    2. 测试注入点（既有测试替换 `agent_runtime.get_model_provider`）。

    新代码请直接用 `app.services.model_providers.gateway.Gateway`。
    """
    if settings.model_provider == "openai_compatible":
        return OpenAICompatibleProvider()
    if settings.model_provider == "ollama":
        # 延迟导入：ollama_provider 依赖本模块的消息类型，顶层导入会成环
        OllamaProvider = _load_ollama_provider().OllamaProvider

        return OllamaProvider()
    if settings.model_provider != "mock":
        raise AppError(
            ErrorCode.MODEL_NOT_CONFIGURED,
            "不支持的 MODEL_PROVIDER，请配置 openai_compatible 或 ollama",
            status_code=424,
        )
    return MockProvider()

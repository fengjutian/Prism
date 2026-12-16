"""Ollama 本地模型适配。

为什么值得单独做一个 provider：Ollama 是**本地 HTTP 服务**，不需要云凭据，
是"完全自托管"场景里最现实的一条模型路径。它的接口和 OpenAI 兼容层不一样：

- 端点 `POST /api/chat`，返回 **NDJSON**（每行一个 JSON），不是 SSE；
- 工具调用的 `arguments` 是**对象**，不是 JSON 字符串；
- 没有 `finish_reason`，用 `done` 字段标记结束。

这几个差异决定了不能直接复用 OpenAI 兼容实现，必须单独写。
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.services.governance.data_egress import check_destination
from app.services.model_providers import ollama_manager
from app.services.model_providers.model_gateway import (
    ModelProvider,
    ModelReply,
    ReasoningDelta,
    StreamDone,
    TextDelta,
    ToolCall,
)


class OllamaProvider(ModelProvider):
    def __init__(
        self,
        transport: httpx.AsyncBaseTransport | None = None,
        base_url: str | None = None,
        timeout: float | None = None,
    ) -> None:
        # transport 可注入，测试里用 MockTransport 打桩，不真的连本地服务
        self._transport = transport
        # 网关按上游传入连接信息；不传则沿用全局配置（今天的唯一用法）。
        self._base_url = base_url
        self._timeout = timeout

    async def stream(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> AsyncIterator[TextDelta | ReasoningDelta | StreamDone]:
        base_url = (self._base_url or settings.ollama_base_url).rstrip("/")
        if not base_url:
            raise AppError(
                ErrorCode.MODEL_NOT_CONFIGURED,
                "Ollama 未配置：请设置 OLLAMA_BASE_URL",
                status_code=424,
            )

        payload: dict[str, Any] = {
            "model": model or settings.ollama_model,
            "messages": messages,
            "stream": True,
            "options": {"temperature": 0.2},
        }
        if tools:
            payload["tools"] = tools

        text_parts: list[str] = []
        calls: list[ToolCall] = []
        # Ollama 把 token 计数放在最后一个 chunk 里（常与 done 同帧）。
        prompt_eval_count: int | None = None
        eval_count: int | None = None

        timeout = httpx.Timeout(
            self._timeout if self._timeout is not None else settings.model_timeout_seconds,
            connect=10.0,
        )
        destination = f"{base_url}/api/chat"
        check_destination("model", destination)
        async with httpx.AsyncClient(transport=self._transport, timeout=timeout) as client:
            try:
                async with client.stream("POST", destination, json=payload) as response:
                    if response.status_code >= 400:
                        body = (await response.aread()).decode("utf-8", "replace")[:500]
                        raise AppError(
                            ErrorCode.MODEL_PROVIDER_ERROR,
                            f"Ollama 返回 {response.status_code}：{body}",
                            status_code=502,
                            # provider_status 原样透出，网关据此判断能不能重试。
                            details={"provider_status": response.status_code},
                        )

                    async for line in response.aiter_lines():
                        if not line.strip():
                            continue
                        try:
                            chunk = json.loads(line)
                        except json.JSONDecodeError:
                            # 流里混入非 JSON 行（例如服务端日志）时跳过，不整条失败
                            continue

                        message = chunk.get("message") or {}
                        thinking = message.get("thinking")
                        if isinstance(thinking, str) and thinking:
                            yield ReasoningDelta(text=thinking)
                        content = message.get("content") or ""
                        if content:
                            text_parts.append(content)
                            yield TextDelta(text=content)

                        for item in message.get("tool_calls") or []:
                            function = item.get("function") or {}
                            name = str(function.get("name") or "")
                            if not name:
                                continue
                            arguments = function.get("arguments")
                            if isinstance(arguments, str):
                                try:
                                    arguments = json.loads(arguments)
                                except json.JSONDecodeError:
                                    arguments = {}
                            if not isinstance(arguments, dict):
                                arguments = {}
                            calls.append(
                                ToolCall(
                                    id=str(item.get("id") or f"call_{len(calls)}"),
                                    name=name,
                                    arguments=arguments,
                                )
                            )

                        # token 计数：prompt_eval_count / eval_count。
                        # 没有就保持 None（缺数据），不用字符数去猜。
                        raw_prompt_count = chunk.get("prompt_eval_count")
                        if isinstance(raw_prompt_count, int) and not isinstance(raw_prompt_count, bool):
                            prompt_eval_count = raw_prompt_count
                        raw_eval_count = chunk.get("eval_count")
                        if isinstance(raw_eval_count, int) and not isinstance(raw_eval_count, bool):
                            eval_count = raw_eval_count

                        if chunk.get("done"):
                            break
            except httpx.HTTPError as exc:
                raise AppError(
                    ErrorCode.MODEL_PROVIDER_ERROR,
                    f"无法连接 Ollama（{base_url}）：{exc.__class__.__name__}",
                    status_code=502,
                ) from exc

        text = "".join(text_parts)
        if not text and not calls:
            raise AppError(
                ErrorCode.MODEL_PROVIDER_ERROR,
                "模型返回了空回复",
                status_code=502,
            )
        yield StreamDone(
            reply=ModelReply(
                text=text,
                tool_calls=tuple(calls),
                prompt_tokens=prompt_eval_count,
                completion_tokens=eval_count,
            )
        )


async def list_installed_models(
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    base_url: str | None = None,
) -> list[str]:
    """这台机器上**已装**的 Ollama 模型名（`GET /api/tags`）。

    「可用模型」目录的一个来源：Ollama 是本机服务，装好的模型就能直接调用。
    协议实现在 `ollama_manager.py`（下载 / 删除也在那里），这里只给出一个
    「模型名列表」的薄封装，调用方不必知道目录结构。
    """
    models = await ollama_manager.list_installed_models(transport=transport, base_url=base_url)
    return [model.name for model in models]

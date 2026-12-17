"""把记忆库的 ``LLMClient`` 协议接到本项目的 AI 网关上。

库只认 ``call_llm(prompt, *, tier, system, ...) -> str``；这里负责：
选模型、走网关（配额 / 熔断 / 用量记账）、把异步 provider 包成同步调用。
提炼在后台线程里跑，没有事件循环，所以 ``asyncio.run`` 是安全的。
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any
from uuid import uuid4

from prism_memory.ports.llm import LLMClientError

from app.services.model_providers.gateway import Gateway
from app.services.model_providers.model_gateway import get_model_provider
from app.services.usage_reporting.quota import QuotaScope

logger = logging.getLogger(__name__)

# 提炼是一次没有 Run 的模型调用；用一次性 run_id，让网关在调用结束时立即结算。
_RUN_PREFIX = "memextract_"


class GatewayLLMClient:
    """``LLMClient`` 的网关实现；每实例绑定一个 Agent 与模型。"""

    def __init__(
        self,
        db: Any,
        *,
        tenant_id: str,
        agent_id: str | None,
        model: str,
        key_id: str = "",
        user_id: str = "",
    ) -> None:
        self._db = db
        self._tenant_id = tenant_id
        self._agent_id = agent_id
        self._model = model
        self._key_id = key_id
        self._user_id = user_id

    def call_llm(
        self,
        prompt: str,
        *,
        tier: str = "light",
        system: str | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        response_format: str = "text",
    ) -> str:
        messages: list[dict[str, Any]] = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        gateway = Gateway(
            scope=QuotaScope(
                key_id=self._key_id or "memory-extract",
                user_id=self._user_id or None,
                agent_id=self._agent_id,
                tenant_id=self._tenant_id,
            ),
            run_id=f"{_RUN_PREFIX}{uuid4().hex}",
            default_provider_factory=get_model_provider,
            db=self._db,
        )
        try:
            reply = asyncio.run(gateway.generate(model=self._model, messages=messages, tools=None))
        except Exception as exc:
            raise LLMClientError(str(exc)) from exc
        return (reply.text or "").strip()

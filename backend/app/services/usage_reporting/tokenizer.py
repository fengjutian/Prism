"""可插拔 token 估算（P4）。

默认仍是字符折算（`chars/3.2`），行为与引入 P4 前逐字节一致；
`GATEWAY_TOKENIZER=tiktoken` 且环境装了 `tiktoken` 时改用真实分词器。
没装 tiktoken 不报错，静默回退字符口径——准入估计不是计费依据。
"""

from __future__ import annotations

import logging
import math
from functools import partial
from importlib import import_module
from typing import Any

from app.core.config import settings

_load_tiktoken = partial(import_module, "tiktoken")


logger = logging.getLogger(__name__)

CHARS_PER_TOKEN = 3.2
_TIKTOKEN_ENCODING = "cl100k_base"


def _encoding():
    try:
        tiktoken = _load_tiktoken()
    except Exception:  # noqa: BLE001 - 可选依赖，缺了就走字符口径
        return None
    try:
        return tiktoken.get_encoding(_TIKTOKEN_ENCODING)
    except Exception:  # noqa: BLE001 - 编码表加载失败也不该让请求失败
        logger.warning("tiktoken 编码加载失败，回退字符估算")
        return None


def count_text(text: str) -> int:
    if settings.gateway_tokenizer == "tiktoken":
        encoding = _encoding()
        if encoding is not None:
            return len(encoding.encode(text or ""))
    return math.ceil(max(0, len(text or "")) / CHARS_PER_TOKEN)


def count_messages(messages: list[dict[str, Any]]) -> int:
    """输入侧 token：字符模式与旧实现完全一致；tiktoken 模式按消息加固定开销。"""
    texts: list[str] = []
    for message in messages:
        content = message.get("content")
        if isinstance(content, str):
            texts.append(content)
        elif isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and isinstance(part.get("text"), str):
                    texts.append(part["text"])
    if settings.gateway_tokenizer == "tiktoken":
        encoding = _encoding()
        if encoding is not None:
            body = sum(len(encoding.encode(text)) for text in texts)
            return body + 4 * len(messages) + 3
    return math.ceil(max(0, sum(len(text) for text in texts)) / CHARS_PER_TOKEN)

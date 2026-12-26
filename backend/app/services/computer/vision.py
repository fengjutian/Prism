"""屏幕视觉理解（内部编号 234）。

截图本身没有意义——模型得**看懂**它，才谈得上「按截图里的按钮」。但模型网关
在 Agent harness 里，不在工具层，所以这里不直接调模型，而是**注入一个分析器**
（analyzer）：工具层把 PNG 字节与提示词交给它，它返回结构化的观察结果。

## 为什么用回调注入而不是直接 import 网关

工具层依赖网关会形成环：网关要调用工具，工具再回调网关。所以这里定义一个
``Analyzer`` 协议，由上层（harness）在启动时注册进来。没有注册时
``analyze_screen`` 返回 ``{"error": "no_analyzer"}`` 而不是抛异常——这样
「视觉能力没装」这件事能被模型看见并降级，而不是整个运行挂掉。

## 结果结构固定

不论分析器返回什么，出去的结果都有同一组字段（``text`` / ``controls`` /
``tables`` / ``anomalies`` / ``uncertain`` / ``raw``）。缺字段补空列表，
这样下游（提示词拼装、审计、UI 展示）不需要到处判空。
"""

from __future__ import annotations

import threading
from collections.abc import Awaitable, Callable
from typing import Any

#: 分析器：接收 ``(png 字节, 提示词)``，返回结构化的观察结果。
Analyzer = Callable[[bytes, str], Awaitable[dict[str, Any]]]

#: 观察结果的固定字段。每个字段都是字符串列表。
_FIELDS: tuple[str, ...] = ("text", "controls", "tables", "anomalies", "uncertain")

_LOCK = threading.Lock()
_ANALYZER: Analyzer | None = None


def register_analyzer(analyzer: Analyzer | None) -> None:
    """注册（或注销）屏幕分析器。传 ``None`` 表示注销。"""
    global _ANALYZER
    with _LOCK:
        _ANALYZER = analyzer


def has_analyzer() -> bool:
    """当前是否已注册分析器。"""
    with _LOCK:
        return _ANALYZER is not None


def normalize_analysis(payload: object) -> dict[str, Any]:
    """把分析器的返回值整理成固定结构。

    - 缺字段 → 空列表；
    - 字段不是列表 → 当成单元素列表（模型偶尔会给字符串）；
    - 列表里的非字符串 → 转成字符串；
    - 整个返回值不是 dict → ``raw`` 记字符串、``error`` 记 ``"invalid_analysis"``。
    """
    if not isinstance(payload, dict):
        result: dict[str, Any] = {field: [] for field in _FIELDS}
        result["raw"] = str(payload)
        result["error"] = "invalid_analysis"
        return result

    result = {}
    for field in _FIELDS:
        value = payload.get(field)
        if value is None:
            result[field] = []
        elif isinstance(value, list):
            result[field] = [item if isinstance(item, str) else str(item) for item in value]
        elif isinstance(value, str):
            result[field] = [value]
        else:
            result[field] = [str(value)]
    raw = payload.get("raw")
    result["raw"] = raw if isinstance(raw, str) else ("" if raw is None else str(raw))
    error = payload.get("error")
    if isinstance(error, str) and error:
        result["error"] = error
    return result


async def analyze_screen(png: bytes, prompt: str = "") -> dict[str, Any]:
    """让已注册的分析器看一张截图。

    没有注册分析器时返回 ``{"error": "no_analyzer"}``（不抛异常），
    调用方可以据此降级。
    """
    with _LOCK:
        analyzer = _ANALYZER
    if analyzer is None:
        return {"error": "no_analyzer"}
    result = await analyzer(png, prompt)
    return normalize_analysis(result)


__all__ = [
    "Analyzer",
    "analyze_screen",
    "has_analyzer",
    "normalize_analysis",
    "register_analyzer",
]

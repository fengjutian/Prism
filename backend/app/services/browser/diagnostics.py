"""Bounded, non-destructive projections of the current browser session's CDP buffers."""

from __future__ import annotations

import hashlib
import re
import time
from collections.abc import Callable
from urllib.parse import urlsplit

from app.core.errors import AppError, ErrorCode

CONSOLE = "browser.console_logs"
FAILED = "browser.failed_requests"
SLOW = "browser.slow_requests"
DESCRIPTIONS = {
    CONSOLE: "查看当前 Agent 浏览器会话近期控制台错误、异常和警告分类及源码行号，不返回日志原文。",
    FAILED: "查看当前 Agent 浏览器会话近期 HTTP 错误和网络失败的状态、类型及资源标识，不返回正文。",
    SLOW: "查看当前 Agent 浏览器会话近期耗时至少 3 秒的非失败请求，按耗时降序返回。",
}
OPTIONS = {"limit": (20, 50), "seconds": (60, 600)}
SCHEMA = {
    "type": "object",
    "properties": {
        key: {"type": "integer", "minimum": 1, "maximum": high, "default": default}
        for key, (default, high) in OPTIONS.items()
    },
    "additionalProperties": False,
}
_CATEGORIES = {
    "typeerror": "TypeError",
    "syntaxerror": "SyntaxError",
    "referenceerror": "ReferenceError",
    "rangeerror": "RangeError",
    "content security policy": "CSP",
    "cors": "CORS",
    "mixed content": "mixed_content",
    "failed to load resource": "resource_error",
    "failed to fetch": "fetch_error",
    "hydration": "hydration",
    "deprecated": "deprecation",
    "err_connection_refused": "connection_refused",
    "err_name_not_resolved": "dns",
    "err_timed_out": "timeout",
    "err_blocked_by_client": "blocked",
    "err_cert_": "certificate",
    "err_connection_reset": "connection_reset",
}
_TYPES = {"document", "stylesheet", "image", "media", "font", "script", "xhr", "fetch", "websocket", "manifest"}


def options(arguments: dict) -> dict:
    values = {key: arguments.get(key, default) for key, (default, _) in OPTIONS.items()}
    if arguments.keys() - OPTIONS.keys() or any(
        type(v) is not int or not 1 <= v <= OPTIONS[k][1] for k, v in values.items()
    ):
        raise AppError(
            ErrorCode.VALIDATION_ERROR, "浏览器诊断仅接受 1 至 50 条记录和 1 至 600 秒时间范围。", status_code=422
        )
    return values


def _resource(url: str, permitted: Callable[[str], bool]) -> dict | None:
    if not url:
        return {"resource": "unknown"}
    try:
        parts = urlsplit(url)
        if parts.scheme not in {"http", "https"} or not permitted(url):
            return None
        # Correlate errors and requests without emitting hosts, path segments or URL credentials.
        key = f"{parts.scheme}:{parts.hostname}:{parts.port}:{parts.path}"
    except ValueError:
        return None
    suffix = re.search(r"\.(js|mjs|jsx|ts|tsx|css|html|json|png|jpg|svg|woff2?)$", parts.path.lower())
    return {
        "resource": hashlib.sha256(key.encode("utf8", errors="replace")).hexdigest()[:12],
        "extension": suffix[1] if suffix else None,
    }


def _category(text: str, fallback: str) -> str:
    lowered = text.lower()
    return next((category for token, category in _CATEGORIES.items() if token in lowered), fallback)


def report(session, name: str, permitted: Callable[[str], bool], *, limit: int, seconds: int) -> dict:
    collect = getattr(getattr(getattr(session, "_internal", None), "debug", None), "snapshot", None)
    if not callable(collect):
        raise AppError(
            ErrorCode.TOOL_EXECUTION_FAILED,
            "当前浏览器会话不支持运行诊断，请检查浏览器组件版本。",
            status_code=503,
        )
    now = time.time()
    snapshot = collect(since=now - seconds, clear=False)
    items = []
    if name == CONSOLE:
        for level, entries in (("error", snapshot.console_errors), ("warning", snapshot.console_warnings)):
            for entry in entries:
                resource = _resource(entry["url"], permitted)
                if resource is None:
                    continue
                items.append(
                    {
                        **resource,
                        "level": level,
                        "category": _category(
                            entry["text"], "exception" if entry["source"] == "exception" else level
                        ),
                        "line_zero_based": entry["line"],
                        "age_ms": max(0, int((now - entry["timestamp"]) * 1000)),
                    }
                )
    else:
        for entry in snapshot.failed_requests if name == FAILED else snapshot.slow_requests:
            resource = _resource(entry["url"], permitted)
            if resource is None:
                continue
            kind = entry["resource_type"].lower()
            method = entry["method"].upper()
            items.append(
                {
                    **resource,
                    "method": method
                    if method in {"GET", "POST", "HEAD", "PUT", "DELETE", "OPTIONS", "PATCH"}
                    else "OTHER",
                    "type": kind if kind in _TYPES else "other",
                    "status": entry["status"] or None,
                    "category": _category(
                        entry["error_text"],
                        "slow" if name == SLOW else "http" if entry["status"] >= 400 else "network",
                    ),
                    "duration_ms": entry["duration_ms"],
                    "age_ms": max(0, int((now - entry["started_at"]) * 1000)),
                }
            )
    items.sort(key=lambda row: -row["duration_ms"] if name == SLOW else row["age_ms"])
    return {
        "scope": "agent_browser_session",
        "seconds": seconds,
        "total": len(items),
        "truncated": len(items) > limit,
        "items": items[:limit],
    }

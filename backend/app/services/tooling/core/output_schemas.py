"""常见内建工具的返回值 JSON Schema。

这些默认值供 Code Mode 生成返回类型存根；工具定义里的 ``output_schema`` 显式声明
时优先使用显式值。目前只覆盖只读、返回值结构稳定的常用工具。
"""

from __future__ import annotations

from typing import Any

_DIRECTORY_ENTRY = {
    "type": "object",
    "properties": {
        "name": {"type": "string"},
        "path": {"type": "string"},
        "type": {"type": "string", "enum": ["file", "dir"]},
        "size": {"type": "integer"},
        "modified_at": {"type": ["string", "null"]},
    },
    "required": ["name", "path", "type"],
    "additionalProperties": False,
}

OUTPUT_SCHEMAS: dict[str, dict[str, Any]] = {
    "echo": {
        "type": "object",
        "properties": {"text": {"type": "string"}},
        "required": ["text"],
        "additionalProperties": False,
    },
    "current_time": {
        "type": "object",
        "properties": {
            "text": {"type": "string"},
            "date": {"type": "string"},
            "time": {"type": "string"},
            "timezone": {"type": "string"},
            "utc_offset": {"type": "string"},
            "weekday_en": {"type": "string"},
            "weekday_zh": {"type": "string"},
            "utc": {"type": "string"},
            "epoch_ms": {"type": "integer"},
            "hint": {"type": "string"},
            "error": {"type": "string"},
        },
        "additionalProperties": False,
    },
    "artifact.read": {
        "type": "object",
        "properties": {
            "invocation_id": {"type": "string"},
            "tool_name": {"type": "string"},
            "offset": {"type": "integer"},
            "limit": {"type": "integer"},
            "total_chars": {"type": "integer"},
            "text": {"type": "string"},
            "eof": {"type": "boolean"},
        },
        "required": [
            "invocation_id",
            "tool_name",
            "offset",
            "limit",
            "total_chars",
            "text",
            "eof",
        ],
        "additionalProperties": False,
    },
    "artifact.list": {
        "type": "object",
        "properties": {
            "count": {"type": "integer"},
            "truncated": {"type": "boolean"},
            "artifacts": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "invocation_id": {"type": "string"},
                        "tool_name": {"type": "string"},
                        "chars": {"type": "integer"},
                        "finished_at": {"type": "string"},
                        "preview": {"type": "string"},
                    },
                    "required": ["invocation_id", "tool_name", "chars", "finished_at", "preview"],
                    "additionalProperties": False,
                },
            },
            "hint": {"type": "string"},
        },
        "required": ["count", "truncated", "artifacts", "hint"],
        "additionalProperties": False,
    },
    "local_directory.list": {
        "type": "object",
        "properties": {
            "path": {"type": "string"},
            "entries": {"type": "array", "items": _DIRECTORY_ENTRY},
            "count": {"type": "integer"},
            "truncated": {"type": "boolean"},
            "hint": {"type": "string"},
        },
        "required": ["path", "entries", "count", "truncated", "hint"],
        "additionalProperties": False,
    },
    "local_directory.glob": {
        "type": "object",
        "properties": {
            "pattern": {"type": "string"},
            "matches": {"type": "array", "items": {"type": "string"}},
            "count": {"type": "integer"},
            "truncated": {"type": "boolean"},
            "hint": {"type": "string"},
        },
        "required": ["pattern", "matches", "count", "truncated", "hint"],
        "additionalProperties": False,
    },
    "local_directory.grep": {
        "type": "object",
        "properties": {
            "pattern": {"type": "string"},
            "matches": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "line": {"type": "integer"},
                        "text": {"type": "string"},
                    },
                    "required": ["path", "line", "text"],
                    "additionalProperties": False,
                },
            },
            "count": {"type": "integer"},
            "scanned_files": {"type": "integer"},
            "truncated": {"type": "boolean"},
            "hint": {"type": "string"},
        },
        "required": ["pattern", "matches", "count", "scanned_files", "truncated", "hint"],
        "additionalProperties": False,
    },
    "local_directory.read": {
        "type": "object",
        "properties": {
            "path": {"type": "string"},
            "text": {"type": "string"},
        },
        "required": ["path", "text"],
        "additionalProperties": False,
    },
    "local_directory.stat": {
        "type": "object",
        "properties": {
            "path": {"type": "string"},
            "type": {"type": "string", "enum": ["file"]},
            "size_bytes": {"type": "integer"},
            "modified_at": {"type": "number"},
        },
        "required": ["path", "type", "size_bytes", "modified_at"],
        "additionalProperties": False,
    },
}


def output_schema_for(name: str) -> dict[str, Any] | None:
    return OUTPUT_SCHEMAS.get(name)

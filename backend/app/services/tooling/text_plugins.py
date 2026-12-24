"""Directory-safe adapters. Never load or execute code from the plugin directory."""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import math
from typing import Any

from app.services.integrations.plugins import PluginSpec, parse_plugin_result

# Only substitute reviewed versions. Edited plugins require the offline executor.
_SOURCES = {
    "base64_codec": "6a42687b24be84194182db224832c3c11a6f4171797d8439650542422129b403",
    "chart_card": "9f05556ab9ea24f359115b8eea81247c9875bc3684ee15070a34ab91e5f38c55",
    "word_count": "47ab26c3210b71c54833319368c2f0fded9e6a39c11f4cfbaddbf8115ad01c01",
}


def supports_text_plugin(spec: PluginSpec) -> bool:
    if (
        spec.name not in _SOURCES
        or spec.kind != "tool"
        or not spec.read_only
        or spec.permissions != ["read:text"]
        or spec.command != ["python", "main.py"]
    ):
        return False
    entry = spec.directory / "main.py"
    try:
        if entry.is_symlink() or not entry.is_file():
            return False
        with entry.open("rb") as stream:
            source = stream.read(65537)
    except OSError:
        return False
    return hashlib.sha256(source.replace(b"\r\n", b"\n")).hexdigest() == _SOURCES[spec.name]


MAX_LABELS = 50
MAX_SERIES = 6
MAX_TITLE = 200


class Invalid(Exception):
    """数据不合法。"""


def _as_number(value: object) -> float | int:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise Invalid("series.values 只能放数字")
    if not math.isfinite(float(value)):
        raise Invalid("series.values 里不能有 NaN / Infinity")
    return value


def _normalise(arguments: dict) -> dict:
    kind = str(arguments.get("kind") or "bar").strip().lower()
    if kind not in ("bar", "line", "pie"):
        raise Invalid("kind 只能是 bar / line / pie")

    labels = arguments.get("labels")
    if not isinstance(labels, list) or not labels:
        raise Invalid("labels 必须是非空数组")
    if len(labels) > MAX_LABELS:
        raise Invalid(f"labels 最多 {MAX_LABELS} 个")
    clean_labels = [str(item) for item in labels]

    series = arguments.get("series")
    if not isinstance(series, list) or not series:
        raise Invalid("series 必须是非空数组")
    if len(series) > MAX_SERIES:
        raise Invalid(f"series 最多 {MAX_SERIES} 条")

    clean_series = []
    for index, item in enumerate(series):
        if not isinstance(item, dict):
            raise Invalid(f"series[{index}] 必须是对象")
        name = str(item.get("name") or "").strip()
        if not name:
            raise Invalid(f"series[{index}].name 不能为空")
        values = item.get("values")
        if not isinstance(values, list):
            raise Invalid(f"series[{index}].values 必须是数组")
        if len(values) != len(clean_labels):
            raise Invalid(
                f"series[{index}].values 有 {len(values)} 个值，labels 有 {len(clean_labels)} 个，两者必须一致"
            )
        clean_series.append({"name": name[:60], "values": [_as_number(v) for v in values]})

    title = str(arguments.get("title") or "").strip()[:MAX_TITLE]
    return {
        "kind": kind,
        "title": title,
        "labels": clean_labels,
        "series": clean_series,
        "show_values": bool(arguments.get("show_values", True)),
    }


def _compute(name: str, args: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    if name == "chart_card":
        data = _normalise(args)
        return {"data": data, "points": len(data["labels"])}
    if name == "word_count":
        text = args.get("text")
        if not isinstance(text, str):
            raise Invalid("text 必须是字符串")
        words = len(text.split())
        if config.get("count_cjk_as_words"):
            words += sum(1 for char in text if "\u4e00" <= char <= "\u9fff")
        return {"chars": len(text), "lines": len(text.splitlines()), "words": words}
    if name != "base64_codec":
        raise ValueError(name)
    mode = str(args.get("mode") or "encode").lower()
    text = str(args.get("text") or "")
    try:
        if mode == "decode":
            result = base64.b64decode(text, validate=True).decode("utf-8")
        else:
            result = base64.b64encode(text.encode("utf-8")).decode("ascii")
    except (binascii.Error, ValueError) as exc:
        raise Invalid(f"转换失败：{exc}") from exc
    return {"mode": mode, "text": result}


def run_text_plugin(name: str, args: dict[str, Any], config: dict[str, Any] | None) -> dict[str, Any]:
    try:
        body = {"ok": True, "result": _compute(name, args, config or {})}
    except (Invalid, OverflowError) as exc:
        body = {"ok": False, "error": str(exc)}
    return parse_plugin_result(json.dumps(body, ensure_ascii=False).encode("utf-8"), "")

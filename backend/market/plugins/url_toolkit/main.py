"""url_toolkit：URL 解析、query 展开与规范化。

只处理 http/https：别的 scheme（javascript:、data:）没有「规范化」的共同语义，
放进来只会给出让人误信的地址。
"""

from __future__ import annotations

import json
import sys
from urllib import parse

TRACKING_KEYS = {"fbclid", "gclid", "mc_eid", "yclid", "igshid"}


def _query_dict(pairs: list[tuple[str, str]]) -> dict:
    result: dict = {}
    for key, value in pairs:
        if key in result:
            existing = result[key]
            if isinstance(existing, list):
                existing.append(value)
            else:
                result[key] = [existing, value]
        else:
            result[key] = value
    return result


def main() -> int:
    try:
        envelope = json.loads(sys.stdin.readline())
    except ValueError:
        print(json.dumps({"ok": False, "error": "请求不是合法 JSON"}, ensure_ascii=False))
        return 0

    arguments = envelope.get("arguments") or {}
    raw = str(arguments.get("url") or "").strip()
    if not raw:
        print(json.dumps({"ok": False, "error": "url 不能为空"}, ensure_ascii=False))
        return 0

    parts = parse.urlsplit(raw)
    if parts.scheme.lower() not in ("http", "https"):
        print(json.dumps({"ok": False, "error": "只接受 http/https URL"}, ensure_ascii=False))
        return 0
    try:
        host = parts.hostname
        port = parts.port
    except ValueError as exc:
        print(json.dumps({"ok": False, "error": f"端口不合法：{exc}"}, ensure_ascii=False))
        return 0
    if not host:
        print(json.dumps({"ok": False, "error": "url 缺少主机名"}, ensure_ascii=False))
        return 0

    pairs = parse.parse_qsl(parts.query, keep_blank_values=True)
    removed = 0
    if bool(arguments.get("strip_tracking")):
        kept = []
        for key, value in pairs:
            if key.lower() in TRACKING_KEYS or key.lower().startswith("utm_"):
                removed += 1
            else:
                kept.append((key, value))
        pairs = kept

    add_query = arguments.get("add_query") or {}
    if not isinstance(add_query, dict):
        print(json.dumps({"ok": False, "error": "add_query 必须是对象"}, ensure_ascii=False))
        return 0
    for key, value in add_query.items():
        pairs = [(existing, item) for existing, item in pairs if existing != key]
        pairs.append((str(key), str(value)))

    default_port = 443 if parts.scheme.lower() == "https" else 80
    netloc = host.lower() if port in (None, default_port) else f"{host.lower()}:{port}"
    normalized = parse.urlunsplit((parts.scheme.lower(), netloc, parts.path or "/", parse.urlencode(pairs), ""))

    print(
        json.dumps(
            {
                "ok": True,
                "result": {
                    "url": raw,
                    "scheme": parts.scheme.lower(),
                    "host": host.lower(),
                    "port": port if port is not None else default_port,
                    "path": parts.path or "/",
                    "fragment": parts.fragment,
                    "query": _query_dict(pairs),
                    "normalized": normalized,
                    "removed_tracking": removed,
                },
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

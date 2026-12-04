"""base64_codec：UTF-8 文本与 Base64 互转。"""

from __future__ import annotations

import base64
import binascii
import json
import sys


def main() -> int:
    request = json.loads(sys.stdin.readline())
    arguments = request.get("arguments") or {}
    text = str(arguments.get("text") or "")
    mode = str(arguments.get("mode") or "encode").lower()

    try:
        if mode == "decode":
            decoded = base64.b64decode(text, validate=True).decode("utf-8")
        else:
            decoded = base64.b64encode(text.encode("utf-8")).decode("ascii")
    except (binascii.Error, UnicodeDecodeError, ValueError) as exc:
        print(json.dumps({"ok": False, "error": f"转换失败：{exc}"}, ensure_ascii=False))
        return 0

    print(json.dumps({"ok": True, "result": {"mode": mode, "text": decoded}}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

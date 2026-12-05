"""hash_text：文本摘要。MD5 只作为兼容历史的工具提供，不是安全边界。"""

from __future__ import annotations

import hashlib
import json
import sys

ALGORITHMS = {"sha256", "sha1", "md5"}


def main() -> int:
    request = json.loads(sys.stdin.readline())
    arguments = request.get("arguments") or {}
    text = str(arguments.get("text") or "")
    algorithm = str(arguments.get("algorithm") or "sha256").lower()

    if algorithm not in ALGORITHMS:
        print(json.dumps({"ok": False, "error": f"不支持的算法：{algorithm}"}, ensure_ascii=False))
        return 0

    digest = hashlib.new(algorithm, text.encode("utf-8")).hexdigest()
    print(
        json.dumps(
            {"ok": True, "result": {"algorithm": algorithm, "digest": digest, "chars": len(text)}},
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

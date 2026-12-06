"""规则式分级建议 CLI（P2）。

用法（在 backend/ 下）：

    python -m scripts.suggest_sensitivity --name 合同.docx --file /path/合同.docx
    python -m scripts.suggest_sensitivity --name notes.md --text "内部会议纪要"
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from app.services.governance.sensitivity import suggest

_MAX_READ_BYTES = 1024 * 1024


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="按文件名/正文给出 L1–L4 分级建议")
    parser.add_argument("--name", default="", help="文件名或文档标题")
    parser.add_argument("--file", default="", help="读取正文的文件路径（最多 1 MB）")
    parser.add_argument("--text", default="", help="直接给正文片段")
    parser.add_argument("--default", default=None, help="未命中规则时的默认级别")
    args = parser.parse_args(argv)

    text = args.text
    if args.file:
        raw = Path(args.file).read_bytes()[:_MAX_READ_BYTES]
        text = raw.decode("utf-8", errors="replace")
    suggestion = suggest(args.name or Path(args.file).name, text, default=args.default)
    print(json.dumps(suggestion.as_dict(), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""把后端 FastAPI 的 OpenAPI 规范导出成 JSON，供前端 codegen 使用。

用法：
    backend/.venv/Scripts/python scripts/export_openapi.py [输出路径]

默认写到 frontend/.runtime/generated/openapi.json。
"""

from __future__ import annotations

import json
import sys
from functools import partial
from importlib import import_module
from pathlib import Path

_load_main = partial(import_module, "app.main")

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = ROOT / "frontend" / ".runtime" / "generated" / "openapi.json"


def main() -> int:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_OUT
    sys.path.insert(0, str(ROOT / "backend"))
    app = _load_main().app

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(app.openapi(), ensure_ascii=False), encoding="utf-8")
    print(f"wrote {out} ({out.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

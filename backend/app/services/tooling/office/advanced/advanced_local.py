"""高级文件与办公工具：实现见 prism-tools，这里只做宿主适配。

宿主要注入两样东西：文件读取（走目录授权）与 OCR（走后端配置的 provider）。
"""

from __future__ import annotations

from prism_tools.engines.advanced import advanced_local as _engine

from app.services.tooling.office._prism import call, reader
from app.services.tooling.office.advanced import advanced_media


def process(kind, op, args, grant, *, read=None):
    return call(
        _engine.process,
        kind,
        op,
        args,
        read or reader(grant),
        recognize=advanced_media._ocr,
    )

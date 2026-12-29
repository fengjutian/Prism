"""图片与 PDF 处理：实现见 prism-tools，这里只做宿主适配。

宿主与包内的差别只在 OCR：包内固定 rapidocr，宿主用后端配置的 provider
（可能是 pytesseract，也可能被显式关闭）。这里把识别入口注入进去，
而不是在宿主侧另写一份块识别实现——两份实现曾经在同一个工具上给出过
不同的结构（一边只有 `text`，一边还带 `blocks` 与 `average_score`）。
"""

from __future__ import annotations

from prism_tools.engines.pro import pro_visual as _engine
from prism_tools.engines.shared.recognition import blocks as recognition_blocks

from app.services.knowledge_base import ocr
from app.services.tooling.office._prism import call

#: 引擎里的图片编码助手。
_save = _engine._save


def _detect(data):
    """本地 rapidocr 的块识别。只有 LocalOcrProvider 有这个能力。"""
    provider = ocr.get_ocr_provider()
    if not isinstance(provider, ocr.LocalOcrProvider):
        raise ValueError
    return recognition_blocks(data, engine=provider.engine())


def blocks(pic):
    return call(_engine.blocks, pic, detect=_detect)


def recognize(op, a, data):
    return call(_engine.recognize, op, a, data, detect=_detect)


def image(op, a, data):
    return call(_engine.image, op, a, data)


def pdf(op, a, data):
    return call(_engine.pdf, op, a, data)

"""媒体处理（PDF / 图片 / 音视频）：实现见 prism-tools，这里只做宿主适配。

宿主与包内最大的差别是 OCR：包内固定用 rapidocr，宿主用自己配置的 provider
（可能是 pytesseract，也可能被显式关闭）。所以这里把识别入口**注入**进引擎，
而不是在宿主侧另写一份 OCR 实现——两份实现曾经在同一个工具上给出过不同结构
（一边只有 `text`，一边还带 `blocks` 与 `average_score`）。
"""

from __future__ import annotations

from prism_tools.engines.advanced import advanced_media as _engine
from prism_tools.engines.shared.recognition import blocks as recognition_blocks
from prism_tools.engines.shared.recognition import lines as recognition_lines

from app.services.knowledge_base import ocr
from app.services.tooling.office._prism import call

#: 引擎的 pymupdf 与锁：别的模块（pro_visual.pdf）直接用。
pymupdf = _engine.pymupdf
_pdf_lock = _engine._pdf_lock


def _blocks(data):
    """本地 rapidocr 的块识别。只有 LocalOcrProvider 有这个能力。"""
    provider = ocr.get_ocr_provider()
    if not isinstance(provider, ocr.LocalOcrProvider):
        raise ValueError
    return recognition_blocks(data, engine=provider.engine())


def _ocr(data):
    """按后端配置的 provider 识别一张位图。

    返回结构与 prism-tools 的 `_ocr` 对齐：`text` 一定有；引擎能给块时
    （本地 rapidocr）再带上 `blocks` 与 `average_score`。
    """
    provider = ocr.get_ocr_provider()
    if isinstance(provider, ocr.DisabledOcrProvider):
        raise ValueError
    if isinstance(provider, ocr.LocalOcrProvider):
        rows = _blocks(data)
        text = "\n".join(" ".join(line) for line in recognition_lines(rows))
        return {
            "text": text[:32000],
            "blocks": rows[:100],
            "average_score": round(sum(r["score"] for r in rows) / len(rows), 4) if rows else 0,
        }
    return {"text": "\n".join(provider.ocr("source.png", data).values())[:32000]}


def pdf(op, a, inputs):
    return call(_engine.pdf, op, a, inputs, recognize=_ocr)


def image(op, a, inputs):
    return call(_engine.image, op, a, inputs, recognize=_ocr)


def av(kind, op, a, paths, inputs):
    return call(_engine.av, kind, op, a, paths, inputs)

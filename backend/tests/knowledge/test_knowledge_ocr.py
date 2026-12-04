"""扫描件 OCR：从**真 PDF** 到识别出的文字。

这里刻意不用假 provider：仓库原来一个真 PDF 二进制样本都没有，
「扫描件」这条路径从来没被端到端跑过。夹具用 pymupdf 现造：

1. 先画一页带字的页面 → 渲染成位图；
2. 再把位图放进一个**只有图、没有文本层**的 PDF。

这就是扫描件：pypdf 抽不出任何文字，pypdfium/pymupdf 渲染出来才有像素。

文字用 ASCII（pymupdf 内置 Helvetica 没有中文字形），这样夹具不依赖
任何系统字体，Windows / Linux / CI 上造出来的东西一样。
"""

from __future__ import annotations

import pytest

from app.core.config import settings
from app.services.knowledge_base import ocr as ocr_module
from app.services.knowledge_base.ocr import (
    DisabledOcrProvider,
    LocalOcrProvider,
    OcrFailed,
    get_ocr_provider,
    ocr_status,
)
from app.services.knowledge_base.parsing import NeedsOcrError, extract_text

pytest.importorskip("pymupdf", reason="生成扫描件夹具需要 pymupdf")

import pymupdf  # noqa: E402

SCAN_TEXT = "INVOICE NUMBER 2024"
MIXED_TEXT = "COVER PAGE TEXT"


def _render_text_image(lines: list[str]) -> bytes:
    """把几行字画成 PNG。"""
    document = pymupdf.open()
    page = document.new_page(width=595, height=140 + 60 * len(lines))
    for index, line in enumerate(lines):
        page.insert_text((60, 80 + index * 60), line, fontsize=36, fontname="helv")
    pixmap = page.get_pixmap(matrix=pymupdf.Matrix(2, 2), alpha=False)
    image = pixmap.tobytes("png")
    document.close()
    return image


def _scanned_pdf(lines: list[str] | None = None) -> bytes:
    """一份只有图、没有文本层的 PDF——也就是「扫描件」。"""
    image = _render_text_image(lines or [SCAN_TEXT])
    document = pymupdf.open()
    page = document.new_page(width=595, height=200)
    page.insert_image(page.rect, stream=image)
    data = document.tobytes()
    document.close()
    return data


def _mixed_pdf() -> bytes:
    """第一页有文本层，第二页是扫描页。"""
    image = _render_text_image([SCAN_TEXT])
    document = pymupdf.open()
    text_page = document.new_page()
    text_page.insert_text((60, 100), MIXED_TEXT, fontsize=28, fontname="helv")
    image_page = document.new_page(width=595, height=200)
    image_page.insert_image(image_page.rect, stream=image)
    data = document.tobytes()
    document.close()
    return data


# ---------------------------------------------------------------------------
# 夹具本身：确认造出来的确实是「没有文本层」的 PDF
# ---------------------------------------------------------------------------


def test_scanned_pdf_has_no_text_layer():
    import io

    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(_scanned_pdf()))
    assert reader.pages
    assert "".join(page.extract_text() or "" for page in reader.pages).strip() == ""


# ---------------------------------------------------------------------------
# 解析层：识别出「哪几页缺文本层」
# ---------------------------------------------------------------------------


def test_extract_text_reports_missing_pages():
    with pytest.raises(NeedsOcrError) as excinfo:
        extract_text("scan.pdf", _scanned_pdf())
    # 整篇都缺 → pages 是全部页码，page_texts 是空的
    assert excinfo.value.pages == [0]
    assert excinfo.value.page_texts == {}


def test_mixed_pdf_keeps_text_layer_pages():
    with pytest.raises(NeedsOcrError) as excinfo:
        extract_text("mixed.pdf", _mixed_pdf())
    error = excinfo.value
    # 只报缺文本层的那一页；有文本层的那页要留在 page_texts 里，
    # 否则 worker 拼回去时会把封面内容丢掉。
    assert error.pages == [1]
    assert MIXED_TEXT in error.page_texts[0]


# ---------------------------------------------------------------------------
# 引擎：真跑一次 OCR
# ---------------------------------------------------------------------------


def test_local_provider_recognizes_the_scan():
    provider = LocalOcrProvider()
    rendered = provider.ocr("scan.pdf", _scanned_pdf())
    assert set(rendered) == {0}
    text = rendered[0].upper()
    assert "INVOICE" in text, f"识别结果里没有 INVOICE：{rendered[0]!r}"


def test_local_provider_only_renders_requested_pages():
    provider = LocalOcrProvider()
    rendered = provider.ocr("mixed.pdf", _mixed_pdf(), pages=[1])
    # 只要了第 1 页，就不该去渲染第 0 页
    assert set(rendered) == {1}


def test_local_provider_rejects_too_many_pages():
    provider = LocalOcrProvider(max_pages=1)
    with pytest.raises(OcrFailed) as excinfo:
        provider.ocr("mixed.pdf", _mixed_pdf(), pages=[0, 1])
    assert "上限" in str(excinfo.value)


# ---------------------------------------------------------------------------
# 引擎选择
# ---------------------------------------------------------------------------


def test_provider_defaults_to_local_when_dependencies_present():
    provider = get_ocr_provider()
    if ocr_module.local_ocr_available():
        assert provider.name == "local"
        assert ocr_status()["available"] is True
    else:  # pragma: no cover - 依赖不在时的降级路径
        assert isinstance(provider, DisabledOcrProvider)


def test_provider_can_be_disabled(monkeypatch):
    monkeypatch.setattr(settings, "knowledge_ocr_provider", "disabled")
    provider = get_ocr_provider()
    assert isinstance(provider, DisabledOcrProvider)
    assert ocr_status()["available"] is False


def test_unknown_provider_explains_the_options(monkeypatch):
    monkeypatch.setattr(settings, "knowledge_ocr_provider", "nope")
    provider = get_ocr_provider()
    assert isinstance(provider, DisabledOcrProvider)
    assert "local" in provider.reason

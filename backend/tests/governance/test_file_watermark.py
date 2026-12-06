"""文件级不可见水印：文本、OOXML、PNG 的写入与读回。"""

from __future__ import annotations

import io
import zipfile

from PIL import Image

from app.core.config import settings
from app.services.governance import file_watermark, watermark

TOKEN = "prism-wm.v1.abc.def"


def test_text_watermark_is_invisible_and_extractable():
    original = "季度预算\n合同编号 A-1\n".encode()
    stamped = file_watermark.embed(original, "预算.txt", TOKEN)
    assert stamped is not None
    assert "PRISM" not in stamped.decode("utf-8")
    assert file_watermark.extract(stamped, "预算.txt") == TOKEN
    assert original.decode("utf-8") in stamped.decode("utf-8")


def test_ooxml_watermark_adds_zip_entry():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("word/document.xml", "<w:document/>")
    stamped = file_watermark.embed(buffer.getvalue(), "合同.docx", TOKEN)
    assert stamped is not None
    with zipfile.ZipFile(io.BytesIO(stamped)) as archive:
        assert "prism-fingerprint.json" in archive.namelist()
        assert "word/document.xml" in archive.namelist()
    assert file_watermark.extract(stamped, "合同.docx") == TOKEN


def test_png_watermark_round_trip():
    image = Image.new("RGBA", (16, 16), (12, 34, 56, 255))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    stamped = file_watermark.embed(buffer.getvalue(), "截图.png", TOKEN)
    assert stamped is not None
    assert file_watermark.extract(stamped, "截图.png") == TOKEN


def test_embed_file_respects_sensitivity_switch(monkeypatch):
    monkeypatch.setattr(settings, "watermark_embed_enabled", True, raising=False)
    monkeypatch.setattr(settings, "watermark_embed_max_bytes", 1024, raising=False)
    monkeypatch.setattr(settings, "sensitivity_enabled", False, raising=False)
    assert watermark.embed_file(b"hello", "a.txt", TOKEN) is None
    monkeypatch.setattr(settings, "sensitivity_enabled", True, raising=False)
    assert watermark.embed_file(b"hello", "a.txt", TOKEN) is not None

from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import Mock

import pytest

from app.services.artifacts import word_preview as preview


def test_scoped_cache(monkeypatch):
    convert = Mock(return_value=("pdf", b"%PDF-test"))
    monkeypatch.setattr(preview, "_office_pdf", convert)
    owner = ("tenant", "user")
    for who, data in [(owner, b"a"), (owner, b"a"), (owner, b"b"), (("tenant", "other"), b"a")]:
        assert preview.preview_pdf_bytes(who, "scoped", data) == b"%PDF-test"
    assert convert.call_count == 3


def test_single_conversion(monkeypatch):
    started = Event()
    release = Event()

    def convert(*args, **kwargs):
        started.set()
        assert release.wait(5)
        return "pdf", b"%PDF-ok"

    spy = Mock(side_effect=convert)
    monkeypatch.setattr(preview, "_office_pdf", spy)
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(preview.preview_pdf_bytes, ("tenant", "actor"), "shared", b"input")
        assert started.wait(5)
        second = pool.submit(preview.preview_pdf_bytes, ("tenant", "actor"), "shared", b"input")
        release.set()
        assert first.result() == second.result() == b"%PDF-ok"
    assert spy.call_count == 1


def test_retry_after_failure(monkeypatch):
    convert = Mock(side_effect=[ValueError(), ("pdf", b"%PDF-retry")])
    monkeypatch.setattr(preview, "_office_pdf", convert)
    with pytest.raises(ValueError):
        preview.preview_pdf_bytes(("tenant", "actor"), "retry", b"input")
    assert preview.preview_pdf_bytes(("tenant", "actor"), "retry", b"input") == b"%PDF-retry"


def test_unavailable_bridge(tmp_path):
    worker = preview.OfficeWorker()
    assert not worker.convert(("tenant", "actor"), str(tmp_path / "soffice"), tmp_path / "source.docx")
    assert worker.process is None

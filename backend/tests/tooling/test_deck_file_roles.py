import asyncio
import re
from types import SimpleNamespace

import pytest

from app.services.artifacts.service import ArtifactStore
from app.services.tooling.office.deck import deck_delivery, deck_pipeline
from app.services.tooling.office.local import local_files


@pytest.mark.parametrize(
    "title, passed, status, label",
    [
        ("项目评审", True, "ready", "正式版"),
        ("项目评审", False, "ready", "草稿"),
        ("项目评审_正式版_2026-12-30_132655", True, "draft", "草稿"),
        ("项目评审_测试稿", True, "ready", "测试稿"),
    ],
)
def test_delivery_file_name(monkeypatch, title, passed, status, label):
    _, body = deck_pipeline.run("ppt.create", {"slides": [{"title": title, "text": "Review"}]}, None)
    report = {"passed": passed, "delivery_status": status}
    saved = []

    def persist(self, *, artifacts, **kwargs):
        saved.append(artifacts[0].source.name)
        return [SimpleNamespace(id="artifact")]

    monkeypatch.setattr(ArtifactStore, "persist", persist)
    monkeypatch.setattr(local_files, "process", lambda *a, **kw: ("pptx", body, report))
    result = asyncio.run(local_files.execute(None, "call", "run", "ppt.finalize", {}, None))
    assert saved == [result["filename"]]
    assert re.fullmatch(rf"项目评审_{label}_\d{{4}}-\d{{2}}-\d{{2}}_\d{{6}}\.pptx", saved[0])


def test_missing_or_contradictory_validation_never_passes():
    assert deck_delivery.delivery_label("Title", {}) == "草稿"
    assert (
        deck_delivery.delivery_label("Title", {"passed": True, "delivery_status": "ready", "revision_pages": [3]})
        == "草稿"
    )

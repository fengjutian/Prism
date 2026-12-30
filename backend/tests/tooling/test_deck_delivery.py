import asyncio
import io
import shutil
from types import SimpleNamespace

import pytest
from pptx import Presentation

from app.services.artifacts.service import ArtifactStore
from app.services.tooling.office.deck import deck_delivery, deck_pipeline
from app.services.tooling.office.local import local_files


def test_topic_sanitizes_cover_and_keeps_timestamp_out_of_stem():
    _, body = deck_pipeline.run("ppt.create", {"slides": [{"title": "项目/计划: Q1_2025-04-05_1200", "text": ""}]}, None)
    assert deck_delivery.topic(body, "ppt") == "项目 计划 Q1"


@pytest.mark.parametrize("heading,items,expected", [
    ("明天就能开始的三件事", "A\nB\nC\nD", [["item_count", 3, 4]]),
    ("Four steps", "A\nB\nC\nD", []),
    ("执行顺序", "1. A\n3. B", [["list_sequence", 1, 3]]),
    ("三项建议 (1/2)", "A\nB", []),
])
def test_list_checks(heading, items, expected):
    _, body = deck_pipeline.run("ppt.create", {"slides": [{"title": heading, "text": items}]}, None)
    assert deck_delivery.consistency(Presentation(io.BytesIO(body)).slides[0]) == expected


@pytest.mark.skipif(not shutil.which("soffice"), reason="LibreOffice required")
def test_long_deck_last_page_blocks_delivery(monkeypatch):
    stored = []
    def save(self, *, artifacts, **kwargs):
        stored.append(artifacts[0].source.read_bytes())
        return [SimpleNamespace(id="draft")]

    monkeypatch.setattr(ArtifactStore, "persist", save)
    slides = [{"title": f"Training {n}", "text": "Schedule\nReview"} for n in range(12)]
    slides.append({"title": "Three steps", "text": "", "visual": {"kind": "steps", "items": ["A", "B", "C", "D"]}})
    result = asyncio.run(local_files.execute(None, "call", "run", "ppt.create_deck", {"slides": slides}, None))
    report = result["validation"]
    assert report["review_batches"] == [[1,2,3,4,5,6], [7,8,9,10,11,12], [13]]
    assert report["rendered_pages"] == 13
    assert report["pages"][-1]["content_issues"] == [["item_count", 3, 4]]
    assert report["delivery_status"] == "draft" and 13 in report["revision_pages"]
    final = deck_pipeline.run("ppt.finalize", {"path": "deck.pptx"}, lambda _: stored[0])
    assert not final["passed"] and final["delivery_status"] == "draft"


def test_incomplete_review_cannot_pass():
    report = {"passed": True, "score": 100, "rendered_pages": 1, "pages": [{"page": 1, "score": 100}]}
    deck_delivery.gate(report, 2)
    assert report["quality_score"] == 0 and not report["passed"]

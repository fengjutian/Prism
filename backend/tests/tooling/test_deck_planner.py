import asyncio
import shutil
from types import SimpleNamespace

import pytest

from app.services.artifacts.service import ArtifactStore
from app.services.tooling.office.deck import deck_advisor, deck_pipeline, deck_planner
from app.services.tooling.office.local import local_files


def test_content_and_rhythm():
    plain = {"title": "Overview", "text": "One\nTwo\nThree"}
    args = {
        "slides": [
            {"title": "技术分享", "text": "Demo"},
            plain,
            plain,
            plain,
            {"title": "A", "text": "Q1: Plan\nQ2: Build"},
            {"title": "B", "text": "原始材料：文档\n输出：摘要"},
            {"title": "C", "text": "Before: A\nAfter: B"},
            {"title": "D", "text": "① 开始\n② 结束"},
            {**plain, "design": "focus"},
        ]
    }
    result = deck_pipeline.structured_slides(args)
    assert result["theme"] == "science"
    assert result["visual_plan"]["sequence"] == [
        "cover",
        "columns",
        "columns",
        "rows",
        "timeline",
        "example",
        "comparison",
        "steps",
        "focus",
    ]
    assert "design" not in plain
    assert result["locked_pages"] == [8]
    assert deck_pipeline.structured_slides(result) == result


def test_automatic_retry_only_bad_pages():
    page = {"title": "Overview", "text": "A\nB"}
    args = deck_planner.plan({"slides": [page, page, page, {**page, "design": "columns"}]})
    args.update(variants=2, automatic=True, auto_redesign=True)
    attempts = []

    def generate(options):
        attempts.append([s["design"] for s in options["slides"]])
        return "pptx", bytes([len(attempts)])

    def inspect(body):
        pages = [{"score": 100, "issues": []} for _ in range(4)]
        pages[3] = {"score": 75, "issues": [["clipped"]]}
        if body == b"\x01":
            pages[1] = {"score": 75, "issues": [["clipped"]]}
        return {"pages": pages}

    _, _, report = asyncio.run(deck_advisor.choose(args, generate, inspect, None, None))
    assert report["redesigned_pages"] == [2]
    assert attempts[0][1] != attempts[1][1]
    assert attempts[0][2:] == attempts[1][2:]


@pytest.mark.parametrize("mode", ["default", "single", "missing"])
def test_default_review(monkeypatch, mode):
    if mode != "missing" and not shutil.which("soffice"):
        pytest.skip("LibreOffice required")
    if mode == "missing":
        monkeypatch.setattr(local_files.shutil, "which", lambda _: None)
    monkeypatch.setattr(ArtifactStore, "persist", lambda *a, **kw: [SimpleNamespace(id="result")])
    args = {
        "slides": [{"title": "Workshop", "text": "Overview"}, {"title": "Roadmap", "text": "Q1: Plan\nQ2: Build"}]
    }
    if mode == "single":
        args["variants"] = 1
    report = asyncio.run(local_files.execute(None, "call", "run", "ppt.create_deck", args, None))["validation"]
    assert report["visual_plan"]["theme"] == "forest"
    assert (
        report["review_status"]
        == {"default": "technical_only", "single": "technical_only", "missing": "renderer_unavailable"}[mode]
    )
    if mode != "missing":
        assert report["rendered_pages"] == 2
    else:
        assert not report["passed"] and report["delivery_status"] == "draft"

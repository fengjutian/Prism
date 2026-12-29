import asyncio
import io
import json
import shutil
import time
from types import SimpleNamespace

import jsonschema
import pytest
from PIL import Image
from pptx import Presentation

from app.services.artifacts.service import ArtifactStore
from app.services.tooling.office.deck import (
    deck_advisor,
    deck_direction,
    deck_pipeline,
    deck_planner,
    deck_quality,
    deck_review,
    deck_studio,
)
from app.services.tooling.office.local import local_files

CASES = [
    ("产品发布会", "亮点", "3倍\n与上一代相比的样例性能提升幅度，测试口径保持一致", "metric"),
    ("技术分享", "系统架构", "客户端\n服务层\n数据库", "architecture"),
    ("年度总结", "年度销量", "2024: 120\n2025: 140", "line"),
    ("经营分析", "区域营收", "华东：12\n华北：14", "column"),
    ("团队培训", "办理流程", "申请\n评审\n归档", "flow"),
    ("商业计划", "策略", "试点区域\n优先在已经具备服务能力的区域内开发首批客户并收集反馈", "asymmetric"),
    ("项目进度", "排期", "Q1: 调研\nQ2: 交付", "timeline"),
    ("学术论文", "结果", "Before: A\nAfter: B", "comparison"),
]


@pytest.mark.parametrize(("topic", "title", "text", "expected"), CASES)
def test_benchmark(topic, title, text, expected):
    args = {"slides": [{"title": topic, "text": "Demo"}, {"title": title, "text": text}]}
    planned = deck_pipeline.structured_slides(args)
    assert planned["visual_plan"]["sequence"] == ["cover", expected]
    _, body = deck_pipeline.run("ppt.create_deck", args, None)
    slide = Presentation(io.BytesIO(body)).slides[1]
    if expected in {"line", "column"}:
        chart = next(s.chart for s in slide.shapes if s.has_chart)
        assert len(chart.series[0].values) == 2
    else:
        assert len(slide.shapes) >= 3
    assert title in slide.shapes.title.text


def test_preferences_and_assets():
    brand = {
        "avoid_dark": True,
        "avoid_cards": True,
        "style": "launch",
        "density": "spacious",
        "assets": {"cover": "pic"},
    }
    jsonschema.validate(brand, deck_studio.PROFILE)
    args = {"brand": brand, "slides": [{"title": "launch", "text": "x"}, {"title": "test", "text": "A\nB"}]}
    mapped = deck_direction.assign_assets(args)
    assert mapped["slides"][0]["visual"]["asset"] == "cover"
    planned = deck_planner.plan(mapped)
    assert planned["theme"] == "navy"
    assert planned["visual_plan"]["sequence"] == ["visual", "rows"]
    assert "visual" not in args["slides"][0]
    assert deck_direction.assign_assets({**args, "preserve_layout": True})["slides"] == args["slides"]


def test_final_montage_and_schema():
    buf = io.BytesIO()
    Image.new("RGB", (60, 30)).save(buf, "PNG")
    batches = []

    def sheet(body, pages):
        batches.append(pages)
        return buf.getvalue()

    async def ask(route, instruction, request, image):
        assert Image.open(io.BytesIO(image)).width == 120
        return {"rhythm": 85, "consistency": 90, "narrative": 78, "revise": [route]}

    assert asyncio.run(deck_quality.overview(b"ppt", 8, sheet, ask, 7))["revise"] == [7]
    assert batches == [list(range(1, 7)), [7, 8]]
    with pytest.raises(jsonschema.ValidationError):
        asyncio.run(deck_quality.overview(b"ppt", 8, sheet, ask, 9))


@pytest.mark.skipif(not shutil.which("soffice"), reason="LibreOffice required")
def test_real_direction_selection(monkeypatch):
    monkeypatch.setattr(ArtifactStore, "persist", lambda *a, **kw: [SimpleNamespace(id="demo")])
    args = {
        "directions": 2,
        "slides": [{"title": "Workshop", "text": "Example"}, {"title": "Plan", "text": "A\nB\nC"}],
    }
    validation = asyncio.run(local_files.execute(None, "call", "run", "ppt.create_deck", args, None))["validation"]
    assert len(validation["directions"]) == 2
    assert sum(bool(d.get("selected")) for d in validation["directions"]) == 1
    assert validation["rendered_pages"] == 2
    json.dumps(validation)


def test_director_and_repair(monkeypatch):
    brand = {"style": "research", "density": "compact", "imagery": "native"}
    story = deck_pipeline.run("ppt.storyboard", {"topic": "A", "brand": brand}, None)
    assert story["design_plan"]["theme"] == "academic"
    assert all(s["kind"] == "text" for s in story["design_plan"]["assets"])
    args = deck_planner.plan(
        {
            "directions": 2,
            "variants": 1,
            "slides": [{"title": "First", "text": "Body"}, {"title": "Second", "text": "One\nTwo"}],
        }
    )
    buf = io.BytesIO()
    Image.new("RGB", (60, 30)).save(buf, "PNG")

    async def ask(route, instruction, request, png):
        if "count" in request:
            return {"scores": [65, 96]}
        if "source_sha256" in request:
            return {
                "reviews": [
                    {"page": n, "scores": deck_review.WEIGHTS, "action": "emphasize_title" if n == 2 else "none"}
                    for n in request["pages"]
                ]
            }
        return {"consistency": 90, "rhythm": 91, "narrative": 88, "revise": [2]}

    def generate(options):
        return deck_pipeline.run("ppt.create_deck", options, None)

    def inspect(data):
        return {"score": 100, "passed": True, "pages": [{"issues": [], "score": 100} for _ in range(2)]}

    monkeypatch.setattr(deck_advisor, "ask", ask)
    _, body, report = asyncio.run(
        deck_advisor.choose(args, generate, inspect, lambda *_: buf.getvalue(), (None, "mock-vision"))
    )
    assert report["directions"][1]["selected"]
    assert report["visual_plan"]["theme"] == "editorial"
    assert report["repairs"] == {2: "emphasize_title"}
    assert not report["passed"] and not report["visual_passed"]
    assert Presentation(io.BytesIO(body)).slides[1].shapes.title.text == "Second"


@pytest.mark.skipif(not shutil.which("soffice"), reason="LibreOffice required")
def test_render_benchmark(monkeypatch, tmp_path):
    monkeypatch.setattr(ArtifactStore, "persist", lambda *a, **kw: [SimpleNamespace(id="demo")])
    args = {
        "slides": [
            {"title": "Benchmark", "text": "Examples"},
            *[{"title": title, "text": text} for _, title, text, _ in CASES],
        ]
    }
    start = time.monotonic()
    report = asyncio.run(local_files.execute(None, "call", "run", "ppt.create_deck", args, None))["validation"]
    sequence = report["visual_plan"]["sequence"]
    metrics = {
        "seconds": round(time.monotonic() - start, 2),
        "technical": report["score"],
        "repeated": sum(a == b for a, b in zip(sequence, sequence[1:], strict=False)),
        "redesigned": report["redesigned_pages"],
        "pages": report["pages"],
    }
    (tmp_path / "deck-benchmark.json").write_text(json.dumps(metrics), encoding="utf8")
    print(json.dumps(metrics))
    assert report["rendered_pages"] == len(CASES) + 1
    assert not any(deck_review._issues(p) for p in report["pages"])

import io
import shutil
from typing import Any
from zipfile import ZipFile

import pytest
from openpyxl import Workbook
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.oxml.ns import qn
from pptx.util import Pt
from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.entities import ToolDefinition
from app.services.artifacts.service import ArtifactStore
from app.services.tooling.core.registry import ToolRegistry
from app.services.tooling.office.deck import deck_charts, deck_pipeline
from app.services.tooling.office.local import local_catalog, local_files
from app.services.tooling.office.shared import document_inputs

SERIES = [{"name": "Actual", "values": [12, 14, 18]}, {"name": "Plan", "values": [14, 15, 16]}]
# 显式标注类型：VISUALS 里每个 dict 的键集不同，mypy 会把它们 join 成
# object，于是 `v["kind"]` 变成「对 object 取下标」而报错。
VISUALS: list[dict[str, Any]] = [
    {
        "kind": kind,
        "categories": [1, 2, 3] if kind in ("bubble", "scatter") else ["A", "B", "C"],
        "series": [{"name": "Total", "values": [10, -15, 20]}]
        if kind == "waterfall"
        else [{**SERIES[0], "sizes": [2, 4, 5]}]
        if kind == "bubble"
        else SERIES[:1]
        if kind == "doughnut"
        else SERIES,
    }
    for kind in deck_charts.KINDS
]
ARCH: dict[str, Any] = {
    "kind": "architecture",
    "layers": [["Gateway"], ["API", "Worker"], ["Store"]],
    "links": [
        {"source": "Gateway", "target": "API"},
        {"source": "Gateway", "target": "Worker"},
        {"source": "API", "target": "Store"},
        {"source": "Worker", "target": "Store"},
    ],
}
SLIDES: list[dict[str, Any]] = [{"title": v["kind"], "text": "", "visual": v} for v in [*VISUALS, ARCH]]


def test_pro_registry(client):
    with SessionLocal() as db:
        local_catalog.register(db)
        tool = db.scalar(select(ToolDefinition).filter_by(name="ppt.create_deck"))
        ToolRegistry.validate_arguments(
            tool,
            {
                "slides": SLIDES,
                "template_artifact_id": "source",
                "transition": "fade",
                "build": "auto",
                "polish": True,
            },
        )


@pytest.mark.parametrize("spec", SLIDES[:-1], ids=list(deck_charts.KINDS))
def test_professional_chart(spec):
    _, body = deck_pipeline.run("ppt.create_deck", {"slides": [spec]}, None)
    chart = Presentation(io.BytesIO(body)).slides[0].shapes[-1].chart
    kind = spec["visual"]["kind"]
    if kind == "combo":
        assert len(chart.plots) == 2
        assert chart._chartSpace.find(".//" + qn("c:lineChart")) is not None
    if kind == "waterfall":
        assert all(s._ser.find(qn("c:invertIfNegative")).get("val") == "0" for s in chart.series)
        assert list(chart.series[0].values) == [0, 0, 0, 0]
        assert list(chart.series[3].values) == [0, 0, 15, 0]
        assert list(chart.series[6].values) == [0, -5, 0, 0]
    with ZipFile(io.BytesIO(body)) as z:
        assert any(name.endswith(".xlsx") for name in z.namelist())
        assert z.testzip() is None


@pytest.mark.parametrize(
    "visual",
    [
        {"kind": "architecture", "layers": [["A"], ["A"]]},
        {"kind": "architecture", "layers": [["A"], ["B"]], "links": [{"source": "A", "target": "unknown"}]},
        {"kind": "bubble", "categories": [1, 2], "series": [{"name": "X", "values": [2, 3], "sizes": [1, 0]}]},
        {"kind": "combo", "categories": ["A", "B", "C"], "series": SERIES[:1]},
        {"kind": "radar", "categories": ["A", "B"], "series": [{"name": "X", "values": [1, 2]}]},
    ],
)
def test_pro_invalid(visual):
    with pytest.raises(ValueError):
        deck_pipeline.run(
            "ppt.create_deck", {"slides": [{"title": "Invalid", "text": "", "visual": visual}]}, None
        )


def test_architecture():
    spec = {"title": "系统架构", "text": "入口 → API → 数据库\n入口 → 队列 → 数据库"}
    _, body = deck_pipeline.run("ppt.create_deck", {"slides": [{"title": "项目", "text": "简介"}, spec]}, None)
    slide = Presentation(io.BytesIO(body)).slides[1]
    assert len(slide.shapes) == 9
    assert len(slide._element.findall(".//" + qn("a:stCxn"))) == 4
    assert len(slide._element.findall(".//" + qn("a:endCxn"))) == 4
    assert len(slide._element.findall(".//" + qn("a:tailEnd"))) == 4


def test_copy_motion():
    slides = [
        {
            "title": "流程",
            "text": "综上所述，交付时间不晚于 2026-12-30。\n复核 20% 的订单。",
            "design": "steps",
            "notes": "原始讲稿",
        },
        {"title": "原样", "text": "综上所述，保持不变。", "polish": False, "transition": "none", "build": "none"},
    ]
    args = {"slides": slides, "transition": "fade", "build": "auto"}
    _, body = deck_pipeline.run("ppt.create_deck", args, None)
    deck = Presentation(io.BytesIO(body))
    first, last = deck.slides
    assert "交付时间不晚于 2026-12-30。" in [s.text for s in first.shapes]
    assert first.notes_slide.notes_text_frame.text == "原始讲稿"
    assert first._element.find(qn("p:transition"))[0].tag == qn("p:fade")
    ids = {str(s.shape_id) for s in first.shapes}
    targets = first._element.findall(".//" + qn("p:spTgt"))
    assert len(targets) == 2 and all(n.get("spid") in ids for n in targets)
    assert last._element.find(qn("p:timing")) is None and last._element.find(qn("p:transition")) is None
    assert any("综上所述" in s.text for s in last.shapes)
    assert slides[0]["text"].startswith("综上所述")


def test_template_copy(tmp_path, monkeypatch):
    template = Presentation()
    for pos in (22, 57):
        slide = template.slides.add_slide(template.slide_layouts[1])
        slide.shapes.title.text = "Private title"
        slide.placeholders[1].text = "Private content"
        slide.notes_slide.notes_text_frame.text = "Private notes"
        slide.shapes.title.left = Pt(pos)
        slide.shapes.title.text_frame.paragraphs[0].font.size = Pt(39)
        slide.background.fill.solid()
        slide.background.fill.fore_color.rgb = RGBColor.from_string("FAEFEA")
    path = tmp_path / "ref.pptx"
    template.save(path)
    monkeypatch.setattr(ArtifactStore, "resolve_input", lambda self, key: path if key == "ok" else None)
    args = {"template_artifact_id": "ok", "slides": [{"title": "Public", "text": "Summary", "template_page": 2}]}
    params, sources = document_inputs.resolve_documents(None, "ppt.create_deck", args)
    _, body = local_files.process("ppt.create_deck", params, None, sources=sources)
    deck = Presentation(io.BytesIO(body))
    slide = deck.slides[0]
    assert deck.slide_width == template.slide_width and slide.shapes.title.left == Pt(57)
    assert slide.shapes.title.text_frame.paragraphs[0].font.size == Pt(39)
    assert str(slide.background.fill.fore_color.rgb) == "FAEFEA"
    with ZipFile(io.BytesIO(body)) as z:
        assert not any(b"Private" in z.read(k) for k in z.namelist())
    with pytest.raises(document_inputs.InvalidArtifact):
        document_inputs.resolve_documents(None, "ppt.create_deck", {**args, "template_artifact_id": "denied"})


def test_excel_chart():
    book = Workbook()
    for row in [("x", "y", "size"), (1, 2, 3), (2, 3, 4)]:
        book.active.append(row)
    buf = io.BytesIO()
    book.save(buf)
    _, body = deck_pipeline.run(
        "ppt.chart_from_excel", {"path": "a.xlsx", "kind": "bubble"}, lambda _: buf.getvalue()
    )
    assert Presentation(io.BytesIO(body)).slides[0].shapes[-1].has_chart


@pytest.mark.skipif(not shutil.which("soffice"), reason="LibreOffice required")
def test_pro_render():
    _, body = deck_pipeline.run("ppt.create_deck", {"slides": SLIDES, "transition": "fade", "build": "auto"}, None)
    report = deck_pipeline.run("ppt.validate", {"path": "all.pptx"}, lambda _: body)
    assert report["rendered_pages"] == len(SLIDES)
    assert all(not p["issues"] for p in report["pages"]), report["pages"]

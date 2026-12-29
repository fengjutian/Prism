import asyncio
import io
import shutil
from types import SimpleNamespace

import pytest
from openpyxl import Workbook
from PIL import Image
from pptx import Presentation
from pptx.oxml.ns import qn

from app.services.artifacts.service import ArtifactStore
from app.services.tooling.office.deck import deck_pipeline
from app.services.tooling.office.local import local_files


def call(name, files=None, **args):
    return deck_pipeline.run("ppt." + name, args, (files or {}).__getitem__)


def make():
    return call(
        "create_deck",
        slides=[
            {"title": "A", "text": "Alpha", "notes": "First"},
            {"title": "B", "text": "Beta", "notes": "Last"},
        ],
    )[1]


def deck(data):
    return Presentation(io.BytesIO(data))


def test_story_and_styles():
    options = {"topic": "Office", "minutes": 6, "points": ["Research", "AI"], "language": "en"}
    plan = call("plan", **options)
    assert sum(p["seconds"] for p in plan["outline"]) == 360
    storyboard = call("storyboard", **options)
    presets = call("template_list")
    assert len(presets["themes"]) >= 20 and len(presets["layouts"]) == 50
    _, data = call("create_deck", slides=storyboard["slides"], theme="gold")
    files = {"d.pptx": data}
    brand = call("extract_theme", files, path="d.pptx")
    assert brand["palette"] == presets["themes"]["gold"]
    for operation in ("apply_theme", "beautify"):
        _, changed = call(operation, files, path="d.pptx", theme="mint", pages=[2])
        assert deck(changed).slides[1].background.fill.fore_color.rgb == (231, 248, 243)
    _, vertical = call("resize", files, path="d.pptx", aspect_ratio="9:16")
    assert deck(vertical).slide_width * 16 == deck(vertical).slide_height * 9


@pytest.mark.parametrize(
    "kind", ["flow", "pyramid", "timeline", "architecture", "fishbone", "matrix", "steps", "metrics"]
)
def test_native_graphics(kind):
    operation = "infographic" if kind in {"matrix", "steps", "metrics"} else "diagram"
    _, data = call(
        operation, {"a.pptx": make()}, path="a.pptx", title="Title", kind=kind, items=["Test", "Go", "Finish"]
    )
    slide = deck(data).slides[-1]
    assert all(any(s.has_text_frame and s.text == t for s in slide.shapes) for t in ("Test", "Go", "Finish"))
    assert not any(s.shape_type == 13 for s in slide.shapes)


def test_excel_illustration_and_rewrite():
    stream = io.BytesIO()
    workbook = Workbook()
    for row in [["Category", "Sales"], ["A", 10], ["B", 50]]:
        workbook.active.append(row)
    workbook.save(stream)
    pic = io.BytesIO()
    Image.new("RGB", (400, 300), "navy").save(pic, "PNG")
    files = {"d.pptx": make(), "img.png": pic.getvalue(), "data.xlsx": stream.getvalue()}
    _, data = call("chart_from_excel", files, path="data.xlsx", baseline="d.pptx")
    chart = deck(data).slides[-1].shapes[-1].chart
    assert list(chart.series[0].values) == [10, 50]
    _, data = call("illustrate", files, path="d.pptx", picture="img.png", page=2)
    assert deck(data).slides[1].shapes[-1].image.size[0] == 1200
    _, data = call(
        "regenerate_slide",
        files,
        path="d.pptx",
        page=2,
        move_to=1,
        title="Changed",
        text="Chinese",
        bilingual=True,
        layout="sidebar-inset",
        transition="fade",
        build="appear",
        notes="Talk",
    )
    slide = deck(data).slides[0]
    assert slide.shapes.title.text == "B\nChanged" and slide.notes_slide.notes_text_frame.text == "Talk"
    assert slide._element.find(qn("p:transition")) is not None
    assert slide._element.find(qn("p:timing")) is not None


@pytest.mark.skipif(not shutil.which("soffice"), reason="LibreOffice unavailable")
def test_vision_and_delivery(tmp_path, monkeypatch):
    files = {"input": tmp_path / "input.pptx"}
    files["input"].write_bytes(make())
    converted = deck_pipeline.advanced_office._office_pdf(".pptx", files["input"].read_bytes())
    monkeypatch.setattr(deck_pipeline.advanced_office, "_office_pdf", lambda *_: converted)
    monkeypatch.setattr(ArtifactStore, "resolve_input", lambda self, ident: files.get(ident))

    def save(self, *, artifacts, **kwargs):
        key = str(len(files))
        files[key] = tmp_path / artifacts[0].source.name
        files[key].write_bytes(artifacts[0].source.read_bytes())
        return [SimpleNamespace(id=key)]

    monkeypatch.setattr(ArtifactStore, "persist", save)

    def run(name, **args):
        return asyncio.run(local_files.execute(None, "call", "run", "ppt." + name, args, None))

    result = run("ai_review", artifact_id="input", pages=[1, 2])
    assert result["artifacts"][0]["artifact_id"] == result["artifact_id"]
    assert Image.open(files[result["artifact_id"]]).width == 1800
    assert not run("finalize", artifact_id="input", expected_pages=3)["passed"]
    assert len(files) == 2
    final = run("finalize", artifact_id="input", expected_pages=2, require_notes=True, aspect_ratio="16:9")
    assert final["validation"]["passed"] and final["source_artifact_id"] == "input"
    assert files[final["artifact_id"]].read_bytes() == files["input"].read_bytes()
    diff = run("compare", artifact_ids=["input", final["artifact_id"]])
    assert Image.open(files[diff["artifact_id"]]).width == 1800


def test_brand_reuse_and_batch_translation():
    pic = io.BytesIO()
    Image.new("RGB", (100, 100), "blue").save(pic, "PNG")
    source = deck(make())
    source.slides[0].shapes.add_picture(io.BytesIO(pic.getvalue()), 0, 0)
    buffer = io.BytesIO()
    source.save(buffer)
    files = {"brand.pptx": buffer.getvalue(), "deck.pptx": make()}
    candidate = call("extract_theme", files, path="brand.pptx")["brand_image_candidates"][0]
    _, branded = call(
        "apply_theme",
        files,
        path="deck.pptx",
        baseline="brand.pptx",
        logo_sha256=candidate["sha256"],
        footer="Example",
    )
    for slide in deck(branded).slides:
        assert slide.shapes[-1].text == "Example" and slide.shapes[-2].image.blob == pic.getvalue()
    _, translated = call(
        "regenerate_slide",
        files,
        path="deck.pptx",
        bilingual=True,
        edits=[{"page": 1, "text": "one"}, {"page": 2, "text": "two"}],
    )
    assert [s.placeholders[1].text for s in deck(translated).slides] == ["Alpha\none", "Beta\ntwo"]

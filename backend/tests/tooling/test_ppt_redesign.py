import io
import json
import shutil
from zipfile import ZipFile

import pytest
from PIL import Image
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE
from pptx.util import Inches, Pt
from prism_tools.engines.deck import slide_design
from prism_tools.engines.pro import pro_documents

from app.services.tooling.office.local import local_files


def saved(deck):
    buf = io.BytesIO()
    deck.save(buf)
    return buf.getvalue()


def photo(n):
    buf = io.BytesIO()
    Image.new("RGB", (n, n), "teal").save(buf, "PNG")
    return buf.getvalue()


def source():
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[1])
    slide.shapes.title.text = "经营进展"
    slide.placeholders[1].text = "第一阶段完成交付。项目增长20%，建议继续跟进。" * 11
    slide.notes_slide.notes_text_frame.text = "原始备注"
    page = deck.slides.add_slide(deck.slide_layouts[6])
    group = page.shapes.add_group_shape()
    sub = group.shapes.add_group_shape()
    sub.shapes.add_textbox(Inches(1), Inches(1), Inches(2), Inches(1)).text = "说明"
    sub.shapes.add_picture(io.BytesIO(photo(40)), Inches(1), Inches(1), width=Inches(2))
    group.left = Inches(3)
    group.width = Inches(4)
    table = page.shapes.add_table(3, 2, Inches(1), Inches(4), Inches(4), Inches(2)).table
    for row, values in enumerate([("区域", "收入"), ("东", "60"), ("西", "40")]):
        for col, value in enumerate(values):
            table.cell(row, col).text = value
    info = CategoryChartData()
    info.categories = ["A", "B"]
    info.add_series("sample", [1, 2])
    page.shapes.add_chart(XL_CHART_TYPE.PIE, Inches(2), Inches(4), Inches(4), Inches(2), info)
    return saved(deck)


def run(body, **opts):
    return pro_documents.ppt("redesign", {"data": opts}, [body])[1]


def test_review_and_chart_conversion():
    body = source()
    report = pro_documents.ppt("review", {}, [body])["pages"][1]
    assert report["center"] and report["type"] == "chart"
    assert any(item["depth"] == 2 for item in report["objects"])
    overlaps = [item[3:] for item in report["issues"] if item[0] == "overlap"]
    assert ["text", "picture"] in overlaps and ["table", "chart"] in overlaps
    updated = Presentation(io.BytesIO(run(body, pages=[2], charts=True)))
    assert len(updated.slides) == 3
    assert updated.slides[0].shapes.title.text == "经营进展"
    assert updated.slides[1].shapes[1].has_table
    assert updated.slides[2].shapes[-1].chart.series[0].values == (60, 40)


def test_split_summary_versions_and_restore():
    body = source()
    revised = run(body, pages=[1], split=True, refresh=True)
    deck = Presentation(io.BytesIO(revised))
    assert len(deck.slides) > 2 and deck.slides[-1].shapes[1].has_table
    text = "".join(s.placeholders[1].text.replace("\n", "") for s in list(deck.slides)[:-1])
    assert text == Presentation(io.BytesIO(body)).slides[0].placeholders[1].text
    short = Presentation(io.BytesIO(run(body, pages=[1], summarize=True)))
    assert text in short.slides[0].notes_slide.notes_text_frame.text
    assert "原始备注" in short.slides[0].notes_slide.notes_text_frame.text
    assert len(short.slides[0].placeholders[1].text) < 140
    archive = pro_documents.ppt("versions", {}, [body, revised])[1]
    with ZipFile(io.BytesIO(archive)) as versions:
        assert len(json.loads(versions.read("versions.json"))) == 2
        assert pro_documents.ppt("rollback", {}, [versions.read("v001.pptx")])[1] == body
    with pytest.raises(ValueError):
        run(body, pages=[99])


def test_image_replacement_and_acl(monkeypatch, tmp_path):
    body = source()
    report = pro_documents.ppt("review", {}, [body])["pages"][1]
    key = next(item[1] for item in report["issues"] if item[0] == "low_resolution")
    args = {"path": "a.pptx", "data": {"images": {key: "artifact:cover.png"}}}
    monkeypatch.setattr(local_files.ArtifactStore, "resolve_input", lambda self, name: None)
    with pytest.raises(ValueError):
        local_files._ppt_inputs(None, args)
    file = tmp_path / "large.png"
    file.write_bytes(photo(650))
    monkeypatch.setattr(local_files.ArtifactStore, "resolve_input", lambda self, name: file)
    inputs = local_files._ppt_inputs(None, args)
    inputs["a.pptx"] = tmp_path / "a.pptx"
    inputs["a.pptx"].write_bytes(body)
    _, result = local_files.pro_local.process("ppt", "redesign", args, None, inputs=inputs)
    slide = Presentation(io.BytesIO(result)).slides[1]
    assert slide.shapes[0].shapes[0].shapes[1].image.size == (650, 650)


@pytest.mark.parametrize("style", ["matrix", "flow", "pyramid", "funnel", "architecture"])
def test_editable_diagrams(style):
    data = run(source(), diagram={"page": 1, "kind": style, "title": "Plan", "labels": ["A", "B", "C", "D"]})
    deck = Presentation(io.BytesIO(data))
    assert [s.text for s in list(deck.slides[1].shapes)[-4:]] == list("ABCD")


def test_grid_fonts_and_page_scope(monkeypatch):
    deck = Presentation()
    page = deck.slides.add_slide(deck.slide_layouts[6])
    for i, left in enumerate([10, 120, 300]):
        box = page.shapes.add_textbox(Pt(left), Pt(100 + i), Pt(60), Pt(40))
        box.text = "注：单位"
        box.text_frame.paragraphs[0].runs[0].font.name = "Missing"
    monkeypatch.setattr(slide_design, "fonts", lambda: {"microsoft yahei": "Microsoft YaHei"})
    shapes = Presentation(io.BytesIO(run(saved(deck)))).slides[0].shapes
    assert [s.left.pt for s in shapes] == [10, 155, 300]
    assert len({s.top for s in shapes}) == 1
    font = shapes[0].text_frame.paragraphs[0].runs[0].font
    assert font.name == "Microsoft YaHei" and font.size.pt == 12


@pytest.mark.skipif(not shutil.which("soffice") or not slide_design.pymupdf, reason="Local renderer unavailable")
def test_real_preview():
    preview = run(source(), pages=[1], refresh=True, summarize=True, preview=1)
    with Image.open(io.BytesIO(preview)) as result:
        assert result.width == 1920


def test_restore_version_directly_from_artifact_and_add_illustration():
    body = source()
    spec = {"page": 1, "title": "New", "image": "artifact:id.png"}
    revised = pro_documents.ppt(
        "redesign", {"data": {"illustration": spec}}, [body], read_image=lambda _: photo(300)
    )[1]
    page = Presentation(io.BytesIO(revised)).slides[1]
    assert page.shapes.title.text == "New" and page.shapes[-1].image.size == (300, 300)
    archive = pro_documents.ppt("versions", {}, [body, revised])[1]
    args = {"path": "artifact:history.zip", "data": {"version": 2}}
    assert pro_documents.ppt("rollback", args, [archive])[1] == revised
    args["data"]["version"] = 3
    with pytest.raises(ValueError):
        pro_documents.ppt("rollback", args, [archive])

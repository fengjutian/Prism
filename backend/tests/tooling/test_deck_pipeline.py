import io
import shutil
from zipfile import ZipFile

import pytest
from pptx import Presentation
from sqlalchemy import select

from app.core.errors import AppError
from app.db.session import SessionLocal
from app.models.entities import ToolDefinition
from app.services.tooling.core.registry import ToolRegistry
from app.services.tooling.office.deck import deck_pipeline
from app.services.tooling.office.local import local_catalog, local_files

SLIDES = [
    {"title": title, "text": "先整理素材，再请 AI 提炼重点。\n逐条核对事实和截止日期。", "notes": "逐页讲稿"}
    for title in [
        "如何用 AI 提高团队办公效率",
        "常见痛点",
        "会议纪要示例",
        "周报示例",
        "信息安全与人工复核",
        "行动清单",
    ]
]


def create():
    return local_files.process("ppt.create_deck", {"slides": SLIDES}, None)[1]


def invoke(body, name, **args):
    return deck_pipeline.run("ppt." + name, {"path": "deck.pptx", **args}, lambda _: body)


def test_schemas(client):
    with SessionLocal() as db:
        local_catalog.register(db)
        local_catalog.register(db)
        for name in deck_pipeline.TOOLS:
            tool = db.scalar(select(ToolDefinition).filter_by(name=name))
            args = {"artifact_id": "deck"}
            if name in {"ppt.plan", "ppt.storyboard"}:
                args = {"topic": "Release"}
            if name == "ppt.template_list":
                args = {}
            if name in {"ppt.diagram", "ppt.infographic"}:
                args.update(items=["A", "B"], title="Title", kind="flow" if name == "ppt.diagram" else "matrix")
            if name == "ppt.resize":
                args["aspect_ratio"] = "9:16"
            if name == "ppt.compare":
                args = {"artifact_ids": ["before", "after"]}
            if name in {"ppt.illustrate", "ppt.regenerate_slide"}:
                args["page"] = 1
            if name == "ppt.illustrate":
                args["picture_artifact_id"] = "img"
            if name == "ppt.chart_from_excel":
                args["baseline_artifact_id"] = "presentation"
            if name == "ppt.create_deck":
                args = {"slides": SLIDES, "theme": "dark"}
            if name == "ppt.batch_notes":
                args["notes"] = [{"page": 1, "text": "hi"}]
            ToolRegistry.validate_arguments(tool, args)
            with pytest.raises(AppError):
                ToolRegistry.validate_arguments(tool, {**args, "path": "extra.pptx"})


def test_batch_and_repair():
    original = create()
    notes = [{"page": 2, "text": "second"}, {"page": 4, "text": "fourth"}]
    with pytest.raises(ValueError):
        invoke(original, "batch_notes", notes=notes * 2)
    _, body = invoke(original, "batch_notes", notes=notes)
    deck = Presentation(io.BytesIO(body))
    assert deck.slide_width * 9 == deck.slide_height * 16
    assert [s.notes_slide.notes_text_frame.text for s in deck.slides][:4] == [
        "逐页讲稿",
        "second",
        "逐页讲稿",
        "fourth",
    ]
    deck.slides[1].shapes.title.left = -500000
    deck.slides[2].shapes.title.left = -500000
    output = io.BytesIO()
    deck.save(output)
    _, body = invoke(output.getvalue(), "auto_layout", pages=[2])
    deck = Presentation(io.BytesIO(body))
    assert deck.slides[1].shapes.title.left == 0 and deck.slides[2].shapes.title.left < 0
    _, body = invoke(body, "auto_fix")
    assert Presentation(io.BytesIO(body)).slides[2].shapes.title.left == 0


@pytest.mark.skipif(not shutil.which("soffice"), reason="LibreOffice unavailable")
def test_render_and_validate(monkeypatch):
    body = create()
    converted = deck_pipeline.advanced_office._office_pdf(".pptx", body)
    monkeypatch.setattr(deck_pipeline.advanced_office, "_office_pdf", lambda *_: converted)
    report = invoke(body, "validate", expected_pages=6, aspect_ratio="16:9", require_notes=True)
    assert report["passed"], report
    assert report["rendered_pages"] == 6
    wrong = invoke(body, "validate", expected_pages=7, aspect_ratio="4:3")
    assert not wrong["passed"] and wrong["errors"] == ["page_count", "aspect_ratio"]
    _, missing = invoke(body, "batch_notes", notes=[{"page": 2, "text": ""}])
    assert not invoke(missing, "validate", require_notes=True)["passed"]
    assert invoke(body, "visual_review")["pages"] == report["pages"]
    ext, png = invoke(body, "render", page=1)
    assert ext == "png" and png.startswith(b"\x89PNG")
    ext, archive = invoke(body, "render")
    with ZipFile(io.BytesIO(archive)) as images:
        assert ext == "zip" and len(images.namelist()) == 6 and images.read("slide-001.png") == png

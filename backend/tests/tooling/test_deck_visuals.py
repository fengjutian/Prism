import hashlib
import io
import shutil
from zipfile import ZipFile

import pytest
from PIL import Image
from pptx import Presentation
from pptx.enum.chart import XL_CHART_TYPE
from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.entities import ToolDefinition
from app.services.artifacts.service import ArtifactStore
from app.services.tooling.core.registry import ToolRegistry
from app.services.tooling.office.deck import deck_pipeline, deck_review
from app.services.tooling.office.deck.deck_preview import preview_copy
from app.services.tooling.office.local import local_catalog, local_files
from app.services.tooling.office.shared import document_inputs

CHART = {"kind": "auto", "categories": ["Q1", "Q2", "Q3"], "series": [{"name": "Units", "values": [2, 5, 4]}]}
FLOW = {"kind": "flow", "items": ["Start", "Review", "Finish"]}
ICONS = {"kind": "icons", "items": [{"icon": "document", "label": "Notes"}, {"icon": "data", "label": "Data"}]}


def slides(*items):
    return {"slides": [{"title": item["kind"], "text": "", "notes": "Cue", "visual": item} for item in items]}


def make(*items):
    return local_files.process("ppt.create_deck", slides(*items), None)[1]


def test_new_visual_schema(client):
    with SessionLocal() as db:
        local_catalog.register(db)
        tool = db.scalar(select(ToolDefinition).filter_by(name="ppt.create_deck"))
        ToolRegistry.validate_arguments(
            tool, slides(CHART, FLOW, ICONS, {"kind": "image", "picture_artifact_id": "img"})
        )
        tool = db.scalar(select(ToolDefinition).filter_by(name="ppt.auto_fix"))
        ToolRegistry.validate_arguments(
            tool,
            {
                "artifact_id": "a",
                "source_sha256": "a" * 64,
                "reviews": [{"page": 1, "scores": deck_review.WEIGHTS, "action": "none"}],
            },
        )


def test_native_chart_and_diagram_preview():
    body = make(CHART, FLOW, ICONS)
    deck = Presentation(io.BytesIO(body))
    assert len(deck.slides) == 3
    chart = deck.slides[0].shapes[-1].chart
    assert chart.chart_type == XL_CHART_TYPE.LINE_MARKERS
    assert list(chart.series[0].values) == [2, 5, 4]
    assert deck.slides[1].shapes[-1].text == "Finish"
    assert len(deck.slides[2].shapes) == 5
    assert all(s.notes_slide.notes_text_frame.text == "Cue" for s in deck.slides)
    with ZipFile(io.BytesIO(body)) as archive:
        assert any(n.endswith(".xlsx") for n in archive.namelist())
    with ZipFile(io.BytesIO(preview_copy(body))) as archive:
        assert not any(n.endswith(".xlsx") for n in archive.namelist())
        assert b"numCache" in archive.read("ppt/charts/chart1.xml")
    with pytest.raises(ValueError):
        make({**CHART, "categories": ["Q1", "Q2"]})


def test_inline_picture_authorized_only(monkeypatch, tmp_path):
    image = tmp_path / "test.png"
    Image.new("RGB", (500, 200), "blue").save(image)
    monkeypatch.setattr(ArtifactStore, "resolve_input", lambda self, key: image if key == "allowed" else None)
    args = slides({"kind": "image", "picture_artifact_id": "allowed", "fit": "cover"})
    params, sources = document_inputs.resolve_documents(None, "ppt.create_deck", args)
    _, body = local_files.process("ppt.create_deck", params, None, sources=sources)
    pic = Presentation(io.BytesIO(body)).slides[0].shapes[-1]
    assert pic.crop_left > 0 and pic.crop_left == pic.crop_right
    with pytest.raises(document_inputs.InvalidArtifact):
        document_inputs.resolve_documents(
            None, "ppt.create_deck", slides({"kind": "image", "picture_artifact_id": "denied"})
        )


def test_review_stale_and_rollback():
    body = make(FLOW)
    digest = hashlib.sha256(body).hexdigest()
    reviews = [{"page": 1, "scores": deck_review.WEIGHTS, "action": "align"}]

    def inspect(name, deck, content, args):
        score = 100 if content == body else 70
        return {
            "passed": score == 100,
            "errors": [],
            "score": score,
            "pages": [{"page": 1, "score": score, "issues": []}],
        }

    def damage(deck, slide):
        slide.shapes[0].left = -100000

    with pytest.raises(ValueError):
        deck_review.optimize(body, [1], {"reviews": reviews, "source_sha256": "0" * 64}, inspect, damage)
    _, output, report = deck_review.optimize(
        body, [1], {"reviews": reviews, "source_sha256": digest}, inspect, damage
    )
    assert output == body and not report["rounds"][0]["accepted"]
    assert not report["passed"] and report["needs_vision"] == [1]


@pytest.mark.skipif(not shutil.which("soffice"), reason="LibreOffice")
def test_render_chart_and_fix_without_vision():
    body = make(CHART, FLOW, ICONS)
    _, _, report = deck_pipeline.run("ppt.auto_fix", {"path": "test.pptx", "render_check": True}, lambda _: body)
    assert report["technical_passed"], report
    assert report["needs_vision"] == [1, 2, 3] and not report["passed"]

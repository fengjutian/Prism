import asyncio
import json
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from PIL import Image, ImageDraw
from pptx import Presentation
from sqlalchemy import select

from app.core.errors import AppError
from app.core.tenancy import current_tenant
from app.db.session import SessionLocal
from app.models.entities import ToolDefinition
from app.services.artifacts.service import ArtifactStore
from app.services.tooling.builtin import media
from app.services.tooling.core.registry import ToolRegistry
from app.services.tooling.office.deck import deck_delivery, deck_library, deck_optics, deck_pipeline
from app.services.tooling.office.local import local_catalog, local_files


def sample_png(blank=False):
    img = Image.new("RGB", (1200, 720), "white")
    if not blank:
        draw = ImageDraw.Draw(img)
        for x in range(960, 1180, 32):
            draw.rectangle((x, 100, x + 18, 620), fill="navy")
    buf = BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def test_catalog_selection_and_delivery(tmp_path, monkeypatch):
    meta = {"title": "会议", "source": "licensed", "license": "L01", "expires": "2099-12-31", "approved": True}
    rows = [dict(meta, artifact_id=k) for k in ("a", "b", "denied")]
    rows.extend(
        [
            dict(meta, artifact_id="expired", expires="2000-01-01"),
            dict(meta, artifact_id="unapproved", approved=False),
        ]
    )
    config = tmp_path / "library.json"
    config.write_text(json.dumps({current_tenant(): rows, "other": [dict(meta, artifact_id="foreign")]}))
    monkeypatch.setenv("PRISM_PPT_LIBRARY", str(config))
    paths = {}
    for key in ("a", "b"):
        paths[key] = tmp_path / f"{key}.png"
        paths[key].write_bytes(sample_png(key == "a"))
    with (
        patch.object(ArtifactStore, "resolve_input", side_effect=paths.get) as resolver,
        patch.object(ArtifactStore, "persist", return_value=[SimpleNamespace(id="out")]),
    ):
        result = asyncio.run(
            local_files.execute(None, "i", "r", "ppt.design_memory", {"image_query": "meeting"}, None)
        )
        assert [s["artifact_id"] for s in result["images"]] == ["a", "b"]
        assert {c.args[0] for c in resolver.call_args_list} == {"a", "b", "denied"}
        args = {
            "slides": [{"title": "例会", "text": "讨论安排"}, {"title": "会议案例", "text": "会后发出纪要"}],
            "use_library": True,
        }
        output = asyncio.run(local_files.execute(None, "i", "r", "ppt.create_deck", args, None))
        review = output["validation"]
        picks = review["library_selections"]
        assert picks[0]["selected"]["artifact_id"] == "b"
        assert "blank" in picks[0]["rejected"]
        assert "duplicate" in picks[1]["rejected"]
        assert review["picture_audit"][0]["issues"] == []
        assert "visual" not in args["slides"][0]
        assert deck_library.select_assets({**args, "preserve_layout": True}, [])[1] == []


def test_crop_and_audit():
    image = sample_png()
    visual = {"kind": "image", "picture": "right.png", "fit": "cover"}
    args = {
        "slides": [
            {"title": "Office", "text": "Case", "visual": visual},
            {
                "title": "Canvas",
                "text": "",
                "elements": [{"kind": "visual", "visual": visual, "box": [0.1, 0.22, 0.3, 0.65]}],
            },
        ]
    }
    _, body = deck_pipeline.run("ppt.create_deck", args, lambda _: image)
    deck = Presentation(BytesIO(body))
    for slide in deck.slides:
        pic = next(s for s in slide.shapes if hasattr(s, "crop_left"))
        assert pic.crop_left > pic.crop_right
    report = deck_optics.audit(deck)
    assert "possible_duplicate" in report[1]["issues"]
    assert not report[0]["issues"]
    pic.width *= 2
    assert "distortion" in deck_optics.audit(deck)[1]["issues"]


@pytest.mark.parametrize("issue", ["distortion", "blank", "possible_duplicate"])
def test_image_gate(issue):
    report = {
        "passed": True,
        "rendered_pages": 1,
        "pages": [{"page": 1, "score": 100}],
        "picture_audit": [{"page": 1, "issues": [issue]}],
    }
    deck_delivery.gate(report, 1)
    if issue == "possible_duplicate":
        assert report["delivery_status"] == "ready"
    else:
        assert report["delivery_status"] == "draft" and report["revision_pages"] == [1]


def test_media_review(monkeypatch):
    args = {"prompt": "Office", "ppt_quality": "retry_once"}
    monkeypatch.setenv("PRISM_PPT_IMAGE_RETRY", "1")
    row = SimpleNamespace(id="ok", path="ok.png", sha256="ok", size_bytes=128)
    with (
        patch.object(
            media, "generate_image", side_effect=[(sample_png(True), ".png"), (sample_png(), ".png")]
        ) as generate,
        patch.object(ArtifactStore, "persist", return_value=[row]) as persist,
    ):
        result = asyncio.run(media.run_media_image(None, args, run_id="r", invocation_id="i"))
        assert len(result["picture_checks"]) == 2 and generate.call_count == 2
        persist.assert_called_once()
    monkeypatch.delenv("PRISM_PPT_IMAGE_RETRY")
    with (
        patch.object(media, "generate_image", return_value=(sample_png(True), ".png")) as generate,
        patch.object(ArtifactStore, "persist") as persist,
        pytest.raises(AppError),
    ):
        asyncio.run(media.run_media_image(None, args, run_id="r", invocation_id="i"))
    generate.assert_called_once()
    persist.assert_not_called()


def test_library_schema(client):
    with SessionLocal() as db:
        local_catalog.register(db)
        for name, args in (
            ("ppt.design_memory", {"image_query": "training"}),
            ("ppt.create_deck", {"use_library": True, "slides": [{"title": "Q", "text": "A"}]}),
        ):
            tool = db.scalar(select(ToolDefinition).filter_by(name=name))
            ToolRegistry.validate_arguments(tool, args)

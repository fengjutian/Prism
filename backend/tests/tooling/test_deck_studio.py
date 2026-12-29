import asyncio
import io
import json
import shutil
from types import SimpleNamespace

import pytest
from pptx import Presentation
from sqlalchemy import select

from app.core.request_context import principal_var
from app.db.session import SessionLocal
from app.models.entities import ToolDefinition
from app.services.artifacts.service import ArtifactStore
from app.services.tooling.core.registry import ToolRegistry
from app.services.tooling.office.deck import deck_advisor, deck_canvas, deck_pipeline, deck_review, deck_studio
from app.services.tooling.office.local import local_catalog, local_files

PAGE = {"title": "Plan", "text": "Review\nPublish"}
ICON = {"kind": "icon", "icon": "shield", "box": [0.1, 0.3, 0.2, 0.2]}


def test_registry_studio(client):
    with SessionLocal() as db:
        local_catalog.register(db)
        for name, args in {
            "ppt.icon_library": {"query": "shield"},
            "ppt.content_reduce": {"text": "Review."},
            "ppt.design_memory": {},
            "ppt.save_design": {"profile": {"footer": "test"}},
            "ppt.layout_candidates": {"slides": [PAGE]},
            "ppt.create_deck": {
                "slides": [{**PAGE, "elements": [ICON]}],
                "variants": 2,
                "auto_split": True,
                "use_memory": True,
            },
        }.items():
            tool = db.scalar(select(ToolDefinition).filter_by(name=name))
            ToolRegistry.validate_arguments(tool, args)
            if name == "ppt.save_design":
                assert tool.requires_approval


def test_paginate_canvas():
    page = {**PAGE, "text": "\n".join(map(str, range(7))), "notes": "Cue"}
    args = {"slides": [{**PAGE, "elements": [ICON]}, page]}
    assert deck_studio.paginate(args) == args
    args.update(auto_split=True)
    pages = deck_studio.paginate(args)["slides"][1:]
    assert [len(p["blocks"]) for p in pages] == [3, 2, 2]
    assert [b["body"] for p in pages for b in p["blocks"]] == list(map(str, range(7)))
    assert [p.get("notes") for p in pages] == ["Cue", None, None]
    assert deck_canvas.lookup({"query": "shield"})["items"][0] == "shield"
    deck = Presentation(io.BytesIO(deck_pipeline.run("ppt.create_deck", args, None)[1]))
    assert len(deck.slides) == 4
    assert deck.slides[1].notes_slide.notes_text_frame.text.startswith("Cue")
    with pytest.raises(ValueError):
        deck_pipeline.run("ppt.create_deck", {"slides": [{**PAGE, "elements": [ICON, ICON]}]}, None)


def test_memory_per_user(client):
    with SessionLocal() as db:
        token = principal_var.set(SimpleNamespace(user_id="design1"))
        try:
            data = {"font": "Arial", "assets": {"hero": "img1"}}
            deck_advisor.profile(db, {"profile": data}, write=True)
            assert deck_advisor.personal_settings(db, {"use_memory": True})["brand"] == data
            other = principal_var.set(SimpleNamespace(user_id="design2"))
            try:
                assert not deck_advisor.profile(db, {})["profile"]
            finally:
                principal_var.reset(other)
            deck_advisor.profile(db, {"forget": True}, write=True)
            assert not deck_advisor.profile(db, {})["profile"]
        finally:
            principal_var.reset(token)


def test_review_and_reduce(monkeypatch):
    monkeypatch.setattr(deck_advisor, "require_vision_route", lambda model: None)

    async def generate(**kwargs):
        assert kwargs["tools"] is None
        payload = (
            {"reviews": [{"page": 1, "action": "none", "scores": deck_review.WEIGHTS}]}
            if "image_urls" in kwargs["messages"][1]
            else {"points": ["Invented."]}
        )
        return SimpleNamespace(text=json.dumps(payload))

    route = (SimpleNamespace(generate=generate), "test")
    req = deck_review.review_request(b"body", [1], 1)
    assert asyncio.run(deck_advisor.grade(None, b"png", req))["status"] == "not_configured"
    assert asyncio.run(deck_advisor.grade(route, b"png", req))["status"] == "independent"
    result = asyncio.run(deck_advisor.summarize(route, {"text": "One. Risk. 25 units.", "max_points": 1}))
    assert result["points"] == ["Risk.", "25 units."] and result["exceeds_target"]


def test_regression_rollback():
    values = iter([80, 100, 60])

    def inspect(body):
        return {"pages": [{"score": next(values), "issues": []}]}

    def generate(args):
        return "pptx", args["slides"][0].get("design", "auto").encode()

    _, body, report = asyncio.run(
        deck_advisor.choose({"slides": [PAGE], "variants": 2}, generate, inspect, None, None)
    )
    assert body == b"auto" and report["selected"] == [0]


@pytest.mark.skipif(not shutil.which("soffice"), reason="LibreOffice required")
def test_real_variants(monkeypatch):
    monkeypatch.setattr(ArtifactStore, "persist", lambda *a, **kw: [SimpleNamespace(id="result")])
    args = {"slides": [{"title": "Start", "text": "Demo"}, PAGE], "variants": 2}
    result = asyncio.run(local_files.execute(None, "call", "run", "ppt.create_deck", args, None))
    report = result["validation"]
    assert len(report["variants"]) == 2 and report["review_status"] == "technical_only"

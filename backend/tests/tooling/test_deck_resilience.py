"""Sanitized regression fixtures from the two December 30 desktop training runs."""

import asyncio
import io
from types import SimpleNamespace

import pytest
from pptx import Presentation

from app.core.config import settings
from app.core.errors import AppError
from app.services.tooling.core import work_progress
from app.services.tooling.core.registry import ToolRegistry
from app.services.tooling.office.deck import deck_intent, deck_pipeline, deck_studio, deck_visuals


def make_slides():
    slides = [
        {"title": f"Topic {i}", "text": "Details", "notes": f"Notes for {i}", "design": "rows"}
        for i in range(1, 21)
    ]
    slides[11] = {
        "title": "抽检",
        "data": {"通过": "102", "退款错误": 12, "遗漏": 6},
        "layout": "图表加结论",
        "conclusion": "通过率 85%",
        "notes": "样本 120 条",
    }
    slides[16] = {"title": "审批", "steps": ["修复", "复测", "审阅", "审批"], "notes": "待决定"}
    return deck_studio.normalize_diagrams({"slides": slides, "auto_split": False})


def run_job(monkeypatch, tmp_path, args, scope=("tenant", "actor", "chat")):
    monkeypatch.setattr(settings, "artifact_dir", str(tmp_path))
    events = []

    async def execute():
        with work_progress.track(scope, events.append) as work:
            _, body = await asyncio.to_thread(deck_pipeline.run, "ppt.create_deck", args, None)
        await asyncio.sleep(0)
        return Presentation(io.BytesIO(body)), work, events

    return asyncio.run(execute())


def test_partial_failure_resumes_only_missing_page(monkeypatch, tmp_path):
    args = make_slides()
    original = deck_visuals.visual_slide

    def fail(*args, **kwargs):
        raise ValueError

    monkeypatch.setattr(deck_visuals, "visual_slide", fail)
    with pytest.raises(AppError) as caught:
        run_job(monkeypatch, tmp_path, args)
    assert caught.value.details["failed_pages"] == [17]
    assert 20 in caught.value.details["completed_pages"]
    monkeypatch.setattr(deck_visuals, "visual_slide", original)
    deck, work, events = run_job(monkeypatch, tmp_path, args)
    assert len(deck.slides) == 20 and work.built == {17} and len(work.resumed) == 19
    assert "progress:resume:20:20" in [x.text for x in events]
    assert deck.slides[16].notes_slide.notes_text_frame.text == "待决定"
    assert [list(x.chart.series[0].values) for x in deck.slides[11].shapes if x.has_chart] == [[102, 12, 6]]
    args["slides"][11]["elements"][0]["visual"]["series"][0]["values"][0] = 105
    changed, work, _ = run_job(monkeypatch, tmp_path, args)
    assert work.built == {12}
    assert [list(x.chart.series[0].values) for x in changed.slides[11].shapes if x.has_chart] == [[105, 12, 6]]
    _, work, _ = run_job(monkeypatch, tmp_path, args, ("other", "actor", "chat"))
    assert not work.resumed


def test_bad_canvas_preserves_text_and_notes(monkeypatch, tmp_path):
    elements = [{"kind": "text", "box": [0.05, 0.25, 0.8, 0.3], "text": t} for t in ["first", "second"]]
    args = {"slides": [{"title": "Compare", "text": "", "elements": elements, "notes": "check"}]}
    deck, work, _ = run_job(monkeypatch, tmp_path, args)
    assert work.simplified == {1}
    assert [s.text for s in deck.slides[0].shapes if s.has_text_frame] == ["Compare", "first", "second"]
    assert deck.slides[0].notes_slide.notes_text_frame.text == "check"


def test_preflight_reports_multiple_fields_without_source_values():
    schema = {"properties": {"slides": {"items": {"properties": {"title": {"type": "string"}}}}}}
    tool = SimpleNamespace(name="ppt.create_deck", input_schema=schema)
    with pytest.raises(AppError) as caught:
        ToolRegistry.validate_arguments(tool, {"slides": [{"title": 42}, {"title": False}]})
    assert len(caught.value.details["issues"]) == 2
    assert "42" not in caught.value.message


def test_compact_contract_preserves_canonical_schema():
    schema = {
        "properties": {
            "slides": {"items": {"properties": {"visual": {}, "elements": {}, "layout": {}}, "required": ["text"]}}
        }
    }
    short, _ = deck_intent.model_contract(schema, compact=True)
    assert set(short["properties"]["slides"]["items"]["properties"]) == {"data", "steps", "conclusion"}
    assert "elements" in schema["properties"]["slides"]["items"]["properties"]
    full, _ = deck_intent.model_contract(schema)
    tools = [{"function": {"name": "ppt.create_deck", "parameters": full}}, {"function": {"name": "other"}}]
    small = deck_intent.routed_tools(tools, [], SimpleNamespace(max_input_tokens=8192))
    assert small[0]["function"]["parameters"] == short
    assert small[1] is tools[1]
    assert deck_intent.routed_tools(tools, [], None) is tools
    failure = {"role": "tool", "name": "ppt.create_deck", "content": '{"error":{"code":"tool_arguments_invalid"}}'}
    assert deck_intent.routed_tools(tools, [failure], None) == small
    assert deck_intent.routed_tools(tools, [failure, {"role": "user"}], None) is tools
    assert deck_intent.routed_tools(tools, [failure], SimpleNamespace(ppt_schema="full")) is tools
    assert deck_intent.routed_tools(tools, [], SimpleNamespace(ppt_schema="compact")) == small

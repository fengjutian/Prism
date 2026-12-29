import io
from types import SimpleNamespace

import pytest
from pptx import Presentation
from prism_harness.loop import _denial_keys
from prism_harness.types import ToolCall, ToolOutcome

from app.core.errors import AppError
from app.services.tooling.core.registry import ToolRegistry
from app.services.tooling.office.deck import deck_pipeline, deck_studio, deck_visuals


def fixture_args(kind, items):
    element = {"kind": "visual", "box": [0.08, 0.26, 0.92, 0.64], "visual": {"kind": kind, "items": items}}
    return {"slides": [{"title": "Steps", "text": "", "elements": [element]}]}


@pytest.mark.parametrize("kind", deck_visuals.DIAGRAMS)
def test_diagram_inside_custom_box(kind):
    items = ["Alpha", "Beta", "Gamma", "Delta", "Epsilon"]
    source = fixture_args(kind, {"item": items})
    args = deck_studio.normalize_diagrams(source)
    assert args == fixture_args(kind, items)
    assert source == fixture_args(kind, {"item": items})
    _, data = deck_pipeline.run("ppt.create_deck", args, None)
    deck = Presentation(io.BytesIO(data))
    shapes = list(deck.slides[0].shapes)[1:]
    assert {s.text for s in shapes if s.has_text_frame and s.text} == set(items)
    for shape in shapes:
        assert shape.left >= deck.slide_width * 0.08 - 2
        assert shape.top >= deck.slide_height * 0.26 - 2
        assert shape.left + shape.width <= deck.slide_width + 2
        assert shape.top + shape.height <= deck.slide_height * 0.90 + 2


def test_bad_diagram_reports_page():
    tool = SimpleNamespace(
        name="ppt.create_deck",
        input_schema={"properties": {"slides": {"items": {"properties": {"elements": deck_studio.ELEMENTS}}}}},
    )
    args = fixture_args("steps", {"item": ["secret"], "extra": True})
    with pytest.raises(AppError) as exc:
        ToolRegistry.validate_arguments(tool, deck_studio.normalize_diagrams(args))
    assert "第 1 页" in exc.value.message and "elements[0]" in exc.value.message
    assert "secret" not in exc.value.message
    assert exc.value.code == "tool_arguments_invalid"


def test_invalid_arguments_do_not_trip_policy_breaker():
    call = ToolCall(id="1", name="ppt.create_deck")
    assert not _denial_keys(call, ToolOutcome(status="denied", error_code="tool_arguments_invalid"))
    assert _denial_keys(call, ToolOutcome(status="denied", error_code="policy_denied")) == {call.name}

import asyncio
import json

import httpx
import pytest
from pptx import Presentation

from app.core.config import settings
from app.core.errors import AppError
from app.services.model_providers.model_gateway import OpenAICompatibleProvider
from app.services.tooling.office.deck import deck_delivery, deck_studio


@pytest.mark.parametrize("recover", [True, False])
def test_markup_retry_is_bounded(monkeypatch, recover):
    monkeypatch.setattr(settings, "model_api_key", "sk-test")
    requests = []
    marker = "]<]minimax[>[<tool_call>"

    def handler(request):
        requests.append(json.loads(request.content))
        message = {"content": marker}
        if recover and len(requests) == 2:
            message = {"tool_calls": [{"id": "c1", "function": {"name": "echo", "arguments": "{}"}}]}
        return httpx.Response(200, json={"choices": [{"message": message}]})

    provider = OpenAICompatibleProvider(transport=httpx.MockTransport(handler))
    response = provider.generate(
        model="m",
        messages=[{"role": "user", "content": "test"}],
        tools=[{"type": "function", "function": {"name": "echo", "parameters": {"type": "object"}}}],
    )
    if recover:
        assert len(asyncio.run(response).tool_calls) == 1
    else:
        with pytest.raises(AppError):
            asyncio.run(response)
    assert len(requests) == 2
    assert requests[0]["tools"] == requests[1]["tools"]
    assert marker not in str(requests[1])


def test_canvas_repair_preserves_both_inputs():
    flow = {"kind": "flow", "items": ["A", "B", "C", "D"]}
    box = {"kind": "text", "box": [0.04, 0.74, 0.92, 0.22], "text": "pending"}
    source = {"slides": [{"design": "metrics", "elements": [box], "visual": flow}]}
    slide = deck_studio.normalize_diagrams(source)["slides"][0]
    assert slide["text"] == "" and slide["design"] == "auto"
    assert slide["elements"][0]["box"][3] == 0.2
    assert slide["elements"][1]["visual"] == flow and "visual" not in slide
    assert box["box"][3] == 0.22


def test_each_step_is_not_a_count():
    deck = Presentation()
    page = deck.slides.add_slide(deck.slide_layouts[1])
    page.shapes.title.text = "每一步都要有证据"
    page.placeholders[1].text = "A\nB\nC\nD"
    assert not deck_delivery.consistency(page)
    page.shapes.title.text = "三个步骤"
    assert deck_delivery.consistency(page) == [["item_count", 3, 4]]

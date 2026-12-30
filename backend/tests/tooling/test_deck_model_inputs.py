import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from app.core.errors import AppError
from app.services.governance.secrets import resolve_arguments
from app.services.model_providers.model_gateway import OpenAICompatibleProvider
from app.services.tooling.office.deck import deck_studio


def test_chart_values_preserve_labels_and_secret_checks():
    values = ["102", "12", "6", "3.5", "5%", "1e999", "unknown"]
    chart = {"kind": "bar", "categories": ["001"], "series": [{"name": "Count", "values": values}]}
    source = {"slides": [{"elements": [{"kind": "visual", "visual": chart}]}]}
    args = deck_studio.normalize_diagrams(source)
    agent = SimpleNamespace(secret_names=[])
    with pytest.raises(AppError):
        resolve_arguments(None, agent, args)
    resolved, used = resolve_arguments(None, agent, args, max_depth=9)
    result = resolved["slides"][0]["elements"][0]["visual"]
    assert not used
    assert result["categories"] == ["001"]
    assert result["series"][0]["values"] == [102, 12, 6, 3.5, "5%", "1e999", "unknown"]
    assert values[0] == "102"


def test_minimax_marker_never_streams_as_text():
    asyncio.run(_check_marker())


async def _check_marker():
    provider = OpenAICompatibleProvider()
    chunks = ["draft", "]<]mini", "max[>[<tool_", "call>payload"]
    lines = ["data: " + json.dumps({"choices": [{"delta": {"content": part}}]}) for part in chunks]
    response = httpx.Response(200, text="\n".join(lines))
    seen = []
    with pytest.raises(AppError):
        async for event in provider._consume_sse(response, upstream_to_canonical={}):
            seen.append(event.text)
    assert seen == ["draft"]
    with pytest.raises(AppError):
        provider._parse_whole_body(json.dumps({"choices": [{"message": {"content": "".join(chunks)}}]}).encode())

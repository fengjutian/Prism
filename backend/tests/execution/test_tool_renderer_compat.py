"""Octop octop_ui tool result compatibility."""

from __future__ import annotations

import json

from app.services.tooling.core.gateway import _renderer_from_result


def test_renderer_from_object_envelope():
    assert (
        _renderer_from_result(
            {"octop_ui": {"renderer": "billboard_player", "version": 1}}
        )
        == "billboard_player"
    )


def test_renderer_from_json_string_envelope():
    result = json.dumps({"octop_ui": {"renderer": "  chart_card  "}})
    assert _renderer_from_result(result) == "chart_card"


def test_renderer_from_plain_result_is_empty():
    assert _renderer_from_result({"data": {"title": "x"}}) == ""
    assert _renderer_from_result("not-json") == ""

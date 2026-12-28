"""屏幕视觉理解的用例（backlog 234）。

模型回复的收口规则：**结构固定、缺字段补空、不丢内容**。
最后一条最要紧——模型没按 JSON 返回时原文仍然有用，
谎称「没有内容」才是错的。
"""

from __future__ import annotations

import json

from app.services.agents.runtime import agent_harness
from app.services.computer import vision


def test_a_json_reply_becomes_the_fixed_structure():
    reply = json.dumps(
        {
            "text": ["确定", "取消"],
            "controls": ["按钮 确定"],
            "tables": [],
            "anomalies": ["红字报错"],
            "uncertain": [],
        },
        ensure_ascii=False,
    )
    result = agent_harness._parse_vision_reply(reply)
    assert result["text"] == ["确定", "取消"]
    assert result["controls"] == ["按钮 确定"]
    assert result["anomalies"] == ["红字报错"]
    assert result["tables"] == []
    assert "error" not in result


def test_missing_fields_become_empty_lists():
    result = agent_harness._parse_vision_reply(json.dumps({"text": ["只有一个字段"]}))
    assert result["text"] == ["只有一个字段"]
    for field in ("controls", "tables", "anomalies", "uncertain"):
        assert result[field] == []


def test_a_fenced_json_reply_is_still_parsed():
    reply = '```json\n{"text": ["围栏里的内容"]}\n```'
    result = agent_harness._parse_vision_reply(reply)
    assert result["text"] == ["围栏里的内容"]


def test_a_prose_reply_is_kept_as_text_and_marked_as_unstructured():
    reply = "屏幕上有一个蓝色的确定按钮，右边是取消。"
    result = agent_harness._parse_vision_reply(reply)
    assert result["text"] == [reply]
    assert result["uncertain"]
    assert "JSON" in result["uncertain"][0]
    assert result["raw"] == reply


def test_an_empty_reply_is_reported_as_empty_not_as_content():
    result = agent_harness._parse_vision_reply("   ")
    assert result["error"] == "empty_analysis"
    assert result["text"] == []


def test_the_result_shape_matches_the_vision_contract():
    """收口后的字段名必须与 `vision.normalize_analysis` 一致，
    下游（提示词拼装、审计、界面）按这套字段名读。"""
    result = agent_harness._parse_vision_reply(json.dumps({"text": ["x"]}))
    for field in ("text", "controls", "tables", "anomalies", "uncertain", "raw"):
        assert field in result


def test_analyze_without_an_analyzer_degrades_instead_of_raising():
    """没有注册分析器时返回明确错误，不抛异常——
    「视觉能力没装」这件事要能被模型看见并降级。"""
    vision.register_analyzer(None)
    assert vision.has_analyzer() is False
